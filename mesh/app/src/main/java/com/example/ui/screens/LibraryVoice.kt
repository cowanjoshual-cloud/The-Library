package com.example.ui.screens

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.example.ai.JarvisVoiceEngine
import com.example.ui.PrivateRoomState
import kotlinx.coroutines.delay

/** Hands-free in the private room. Never replay old messages when enabling voice. */
@Composable
fun LibraryVoice(state: PrivateRoomState, send: (String) -> Boolean) {
    val context = LocalContext.current
    val engine = remember {
        JarvisVoiceEngine(context.applicationContext).apply {
            updateVoiceSettings(true, 1.0f, 0.9f, "LOCAL_TTS")
        }
    }
    val speaking by engine.isSpeaking.collectAsStateWithLifecycle()
    val partial by engine.partialTranscript.collectAsStateWithLifecycle()
    var enabled by remember { mutableStateOf(false) }
    var waiting by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    var last by remember { mutableStateOf<String?>(null) }
    val submit by rememberUpdatedState(send)
    val answer = state.messages.lastOrNull { it.sender == "Jarvis" && it.type == "reply" }
    val online = state.connected && state.agents.any { it.name == "Jarvis" && it.online }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        enabled = it
        if (!it) error = "Microphone permission is needed for voice."
    }
    DisposableEffect(engine) { onDispose { engine.shutdown() } }
    LaunchedEffect(online) {
        if (!online) enabled = false
    }
    LaunchedEffect(enabled, answer?.id) {
        if (enabled && answer?.id != null && answer.id != last) {
            last = answer.id
            waiting = true
            engine.stopListening()
            engine.speak(answer.body.orEmpty(), flush = false)
            delay(500)
            waiting = false
        }
    }
    LaunchedEffect(enabled, speaking, waiting) {
        if (!enabled) {
            engine.stopListening()
            engine.stopSpeaking()
            waiting = false
        } else if (!speaking && !waiting) {
            delay(450)
            waiting = true
            engine.startListening(
                onFinalResult = {
                    if (enabled && !submit(it)) error = "Jarvis is offline."
                    waiting = false
                },
                onError = {
                    waiting = false
                    if (!it.contains("no speech", true) && !it.contains("timeout", true)) {
                        enabled = false
                        error = it
                    }
                }
            )
        }
    }
    Row {
        TextButton(enabled = online || enabled, onClick = {
            last = answer?.id
            error = ""
            if (enabled) enabled = false
            else if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED) enabled = true
            else permission.launch(Manifest.permission.RECORD_AUDIO)
        }) { Text(if (enabled) "Stop voice" else "Voice") }
        if (enabled && partial.isNotBlank()) Text(partial)
        if (error.isNotEmpty()) Text(error)
    }
}
