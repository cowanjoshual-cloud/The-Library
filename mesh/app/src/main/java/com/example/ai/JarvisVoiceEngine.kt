package com.example.ai

import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import com.google.firebase.Firebase
import com.google.firebase.ai.GenerativeModel
import com.google.firebase.ai.ai
import com.google.firebase.ai.type.InlineDataPart
import com.google.firebase.ai.type.PublicPreviewAPI
import com.google.firebase.ai.type.ResponseModality
import com.google.firebase.ai.type.SpeechConfig
import com.google.firebase.ai.type.Voice
import com.google.firebase.ai.type.generationConfig
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

private const val TAG = "JarvisVoiceEngine"
private const val GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"
private const val DEFAULT_SAMPLE_RATE = 24_000
private const val TTS_TIMEOUT_MS = 22_000L

class JarvisVoiceEngine(private val context: Context) {

    private data class SpeechRequest(val text: String, val id: String)

    private val engineScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val speechQueue = Channel<SpeechRequest>(Channel.UNLIMITED)
    private val ttsModels = ConcurrentHashMap<String, GenerativeModel>()

    @Volatile
    private var activeSpeechJob: Job? = null

    @Volatile
    private var activeAudioTrack: AudioTrack? = null

    private var fallbackTts: TextToSpeech? = null
    private var fallbackTtsReady = false
    private val pendingFallbackQueue = ArrayDeque<String>()

    private var speechRecognizer: SpeechRecognizer? = null
    private var voiceEnabled = true
    private var speechRate = 1.04f
    private var speechPitch = 0.90f
    private var activeVoiceName = "Schedar"

    private val _isSpeaking = MutableStateFlow(false)
    val isSpeaking: StateFlow<Boolean> = _isSpeaking.asStateFlow()

    private val _isListening = MutableStateFlow(false)
    val isListening: StateFlow<Boolean> = _isListening.asStateFlow()

    private val _partialTranscript = MutableStateFlow("")
    val partialTranscript: StateFlow<String> = _partialTranscript.asStateFlow()

    private val _voiceError = MutableStateFlow<String?>(null)
    val voiceError: StateFlow<String?> = _voiceError.asStateFlow()

    init {
        initFallbackTts()
        startSpeechWorker()
    }

    @OptIn(PublicPreviewAPI::class)
    private fun getOrCreateTtsModel(voiceName: String): GenerativeModel {
        val cleanVoice = voiceName.ifBlank { "Schedar" }
        return ttsModels.getOrPut(cleanVoice) {
            Firebase.ai.generativeModel(
                modelName = GEMINI_TTS_MODEL,
                generationConfig = generationConfig {
                    responseModalities = listOf(ResponseModality.AUDIO)
                    speechConfig = SpeechConfig(voice = Voice(cleanVoice))
                }
            )
        }
    }

    private fun startSpeechWorker() {
        engineScope.launch {
            for (req in speechQueue) {
                if (!voiceEnabled) continue
                val job = engineScope.launch {
                    playSpeechRequest(req.text)
                }
                activeSpeechJob = job
                job.join()
                if (activeSpeechJob == job) {
                    activeSpeechJob = null
                }
            }
        }
    }

    private suspend fun playSpeechRequest(cleanText: String) {
        if (activeVoiceName.equals("LOCAL_TTS", ignoreCase = true)) {
            speakWithAndroidFallback(cleanText, flush = true)
            return
        }

        _isSpeaking.value = true
        val model = getOrCreateTtsModel(activeVoiceName)
        var track: AudioTrack? = null
        var wroteAudio = false
        var headerChecked = false

        try {
            withTimeout(TTS_TIMEOUT_MS) {
                model.generateContentStream(cleanText).collect { chunk ->
                    val parts = chunk.candidates
                        .firstOrNull()
                        ?.content
                        ?.parts
                        .orEmpty()
                        .filterIsInstance<InlineDataPart>()

                    for (part in parts) {
                        val rawBytes = part.inlineData
                        if (rawBytes.isEmpty()) continue

                        if (track == null) {
                            val sampleRate = parseSampleRate(part.mimeType) ?: DEFAULT_SAMPLE_RATE
                            val minBuf = AudioTrack.getMinBufferSize(
                                sampleRate,
                                AudioFormat.CHANNEL_OUT_MONO,
                                AudioFormat.ENCODING_PCM_16BIT
                            ).coerceAtLeast(sampleRate / 2)

                            val created = AudioTrack.Builder()
                                .setAudioAttributes(
                                    AudioAttributes.Builder()
                                        .setUsage(AudioAttributes.USAGE_MEDIA)
                                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                                        .build()
                                )
                                .setAudioFormat(
                                    AudioFormat.Builder()
                                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                                        .setSampleRate(sampleRate)
                                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                                        .build()
                                )
                                .setTransferMode(AudioTrack.MODE_STREAM)
                                .setBufferSizeInBytes(minBuf * 2)
                                .build()
                            created.play()
                            track = created
                            activeAudioTrack = created
                        }

                        var pcmBytes = rawBytes
                        if (!headerChecked) {
                            headerChecked = true
                            // Strip 44-byte RIFF/WAVE header if returned as WAV container
                            if (pcmBytes.size > 44 &&
                                pcmBytes[0] == 'R'.code.toByte() &&
                                pcmBytes[1] == 'I'.code.toByte() &&
                                pcmBytes[2] == 'F'.code.toByte() &&
                                pcmBytes[3] == 'F'.code.toByte()
                            ) {
                                pcmBytes = pcmBytes.copyOfRange(44, pcmBytes.size)
                            }
                        }

                        if (pcmBytes.isNotEmpty()) {
                            var offset = 0
                            while (offset < pcmBytes.size) {
                                val written = track?.write(pcmBytes, offset, pcmBytes.size - offset) ?: break
                                if (written <= 0) break
                                offset += written
                                wroteAudio = true
                            }
                        }
                    }
                }
            }

            if (!wroteAudio) {
                Log.w(TAG, "Gemini TTS returned no audio chunks; using local fallback")
                speakWithAndroidFallback(cleanText, flush = false)
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "Gemini neural TTS failed (${e.message}); falling back to Android TTS", e)
            speakWithAndroidFallback(cleanText, flush = false)
        } finally {
            runCatching {
                track?.let { t ->
                    if (t.playState == AudioTrack.PLAYSTATE_PLAYING) {
                        t.stop()
                    }
                    t.release()
                }
            }
            if (activeAudioTrack == track) {
                activeAudioTrack = null
            }
            _isSpeaking.value = false
        }
    }

    private fun parseSampleRate(mimeType: String?): Int? {
        if (mimeType.isNullOrBlank()) return null
        val match = Regex("""rate=(\d{4,6})""").find(mimeType) ?: return null
        return match.groupValues[1].toIntOrNull()?.takeIf { it in 8000..96000 }
    }

    private fun initFallbackTts() {
        runCatching {
            fallbackTts = TextToSpeech(context.applicationContext) { status ->
                if (status == TextToSpeech.SUCCESS) {
                    val engine = fallbackTts ?: return@TextToSpeech
                    val langResult = engine.setLanguage(Locale.UK)
                    if (langResult == TextToSpeech.LANG_MISSING_DATA ||
                        langResult == TextToSpeech.LANG_NOT_SUPPORTED
                    ) {
                        engine.setLanguage(Locale.US)
                    }
                    // Strictly avoid matching female voices in local fallback
                    runCatching {
                        val maleVoice = engine.voices?.firstOrNull { v ->
                            val lower = v.name.lowercase()
                            !v.isNetworkConnectionRequired &&
                                v.locale.language == "en" &&
                                (lower.contains("male") ||
                                    lower.contains("gbb") ||
                                    lower.contains("gbd") ||
                                    lower.contains("rjs") ||
                                    lower.contains("iom") ||
                                    lower.contains("tpd")) &&
                                !lower.contains("female")
                        }
                        if (maleVoice != null) {
                            engine.voice = maleVoice
                        }
                    }
                    engine.setSpeechRate(speechRate)
                    engine.setPitch(speechPitch.coerceAtMost(0.92f))
                    engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(utteranceId: String?) {
                            _isSpeaking.value = true
                        }

                        override fun onDone(utteranceId: String?) {
                            _isSpeaking.value = false
                        }

                        @Deprecated("Deprecated in Java")
                        override fun onError(utteranceId: String?) {
                            _isSpeaking.value = false
                        }
                    })
                    fallbackTtsReady = true
                    while (pendingFallbackQueue.isNotEmpty()) {
                        val next = pendingFallbackQueue.removeFirst()
                        speakAndroidInternal(next, flush = false)
                    }
                } else {
                    Log.w(TAG, "Local fallback TTS init returned status=$status")
                }
            }
        }.onFailure { e ->
            Log.w(TAG, "Local TTS unavailable on device", e)
        }
    }

    private fun speakWithAndroidFallback(clean: String, flush: Boolean) {
        if (!voiceEnabled || clean.isBlank()) return
        if (!fallbackTtsReady) {
            if (flush) pendingFallbackQueue.clear()
            if (pendingFallbackQueue.size < 4) pendingFallbackQueue.addLast(clean)
            return
        }
        speakAndroidInternal(clean, flush)
    }

    private fun speakAndroidInternal(clean: String, flush: Boolean) {
        val queueMode = if (flush) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD
        val utteranceId = UUID.randomUUID().toString()
        runCatching {
            fallbackTts?.setSpeechRate(speechRate)
            fallbackTts?.setPitch(speechPitch.coerceAtMost(0.92f))
            fallbackTts?.speak(clean, queueMode, null, utteranceId)
        }.onFailure { e ->
            Log.w(TAG, "Fallback TTS speak failed", e)
        }
    }

    fun updateVoiceSettings(
        enabled: Boolean,
        rate: Float,
        pitch: Float,
        voiceName: String = activeVoiceName
    ) {
        voiceEnabled = enabled
        speechRate = rate.coerceIn(0.5f, 2.0f)
        speechPitch = pitch.coerceIn(0.5f, 2.0f)
        activeVoiceName = voiceName.ifBlank { "Schedar" }
        fallbackTts?.setSpeechRate(speechRate)
        fallbackTts?.setPitch(speechPitch.coerceAtMost(0.92f))
        if (!enabled) {
            stopSpeaking()
        }
    }

    fun speak(text: String, flush: Boolean = false) {
        if (!voiceEnabled) return
        val clean = sanitizeForSpeech(text)
        if (clean.isBlank()) return

        if (flush) {
            drainQueueAndInterrupt()
        }
        speechQueue.trySend(SpeechRequest(clean, UUID.randomUUID().toString()))
    }

    private fun drainQueueAndInterrupt() {
        while (speechQueue.tryReceive().isSuccess) {
            // Drain pending queued items
        }
        activeSpeechJob?.cancel()
        runCatching {
            activeAudioTrack?.pause()
            activeAudioTrack?.flush()
        }
        pendingFallbackQueue.clear()
        runCatching { fallbackTts?.stop() }
    }

    fun stopSpeaking() {
        drainQueueAndInterrupt()
        _isSpeaking.value = false
    }

    fun startListening(
        onFinalResult: (String) -> Unit,
        onError: (String) -> Unit
    ) {
        if (!SpeechRecognizer.isRecognitionAvailable(context)) {
            val msg = "Speech recognition service is not available on this device."
            _voiceError.value = msg
            onError(msg)
            return
        }
        stopSpeaking()
        stopListening()
        _voiceError.value = null
        _partialTranscript.value = ""

        runCatching {
            val recognizer = SpeechRecognizer.createSpeechRecognizer(context.applicationContext)
            speechRecognizer = recognizer
            recognizer.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    _isListening.value = true
                }

                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {
                    _isListening.value = false
                }

                override fun onError(error: Int) {
                    _isListening.value = false
                    val msg = when (error) {
                        SpeechRecognizer.ERROR_NO_MATCH -> "Didn't catch that. Try again."
                        SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No speech detected."
                        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone permission required."
                        else -> "Voice input error ($error)"
                    }
                    _voiceError.value = msg
                    onError(msg)
                }

                override fun onResults(results: Bundle?) {
                    _isListening.value = false
                    val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    val best = matches?.firstOrNull()?.trim().orEmpty()
                    _partialTranscript.value = ""
                    if (best.isNotEmpty()) {
                        onFinalResult(best)
                    } else {
                        onError("No speech recognized.")
                    }
                }

                override fun onPartialResults(partialResults: Bundle?) {
                    val partial = partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        .orEmpty()
                    _partialTranscript.value = partial
                }

                override fun onEvent(eventType: Int, params: Bundle?) {}
            })

            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            }
            recognizer.startListening(intent)
        }.onFailure { e ->
            _isListening.value = false
            val msg = e.localizedMessage ?: "Failed to start voice input"
            _voiceError.value = msg
            onError(msg)
        }
    }

    fun stopListening() {
        runCatching {
            speechRecognizer?.stopListening()
            speechRecognizer?.destroy()
        }
        speechRecognizer = null
        _isListening.value = false
    }

    fun shutdown() {
        stopListening()
        stopSpeaking()
        engineScope.cancel()
        runCatching {
            fallbackTts?.stop()
            fallbackTts?.shutdown()
        }
        fallbackTts = null
    }

    private fun sanitizeForSpeech(text: String): String {
        return text
            .replace(Regex("`[^`]*`"), "")
            .replace(Regex("\\[MESH_PATCH\\][\\s\\S]*?\\[/MESH_PATCH\\]"), "")
            .replace("*", "")
            .replace("#", "")
            .replace("->", " to ")
            .replace("<->", " and ")
            .trim()
            .take(500)
    }

    companion object {
        val AVAILABLE_VOICES = listOf(
            "Schedar" to "Schedar · Calm Jarvis",
            "Orus" to "Orus · Crisp Analytical",
            "Fenrir" to "Fenrir · Rich Baritone",
            "Alnilam" to "Alnilam · Calm Tactical",
            "Puck" to "Puck · Fast Lively",
            "LOCAL_TTS" to "Offline Device TTS"
        )
    }
}
