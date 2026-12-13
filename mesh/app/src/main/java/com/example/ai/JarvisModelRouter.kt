package com.example.ai

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

internal enum class JarvisModel(val id: String, val timeoutMs: Long) {
    HYDROGEN("gemini-4-hydrogen", 18_000L),
    REASONING("gemini-3.8-flash", 16_000L),
    BALANCED("gemini-3.6-flash", 11_000L),
    ALTERNATE_LITE("gemini-3.1-flash-lite", 10_000L),
    LITE("gemini-3.5-flash-lite", 15_000L)
}

internal enum class JarvisModelFailure {
    QUOTA, RETRYABLE, FATAL
}

internal class UnusableJarvisResponse(message: String, cause: Throwable? = null) :
    IllegalStateException(message, cause)

internal class JarvisModelRouter(
    private val nowMs: () -> Long,
    private val classifyFailure: (Exception) -> JarvisModelFailure,
    private val onRetry: (JarvisModel, String) -> Unit = { _, _ -> }
) {
    private val quotaCooldownUntil = ConcurrentHashMap<JarvisModel, Long>()

    suspend fun <T : Any> generate(
        candidates: List<JarvisModel>,
        attempt: suspend (JarvisModel) -> T
    ): T {
        var lastFailure: Exception? = null
        for (model in candidates) {
            currentCoroutineContext().ensureActive()
            if ((quotaCooldownUntil[model] ?: Long.MIN_VALUE) > nowMs()) continue
            try {
                val result = withTimeoutOrNull(model.timeoutMs) { attempt(model) }
                if (result != null) return result
                lastFailure = IllegalStateException("Jarvis model timed out")
                onRetry(model, "timeout")
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val failure = classifyFailure(error)
                if (failure == JarvisModelFailure.FATAL) throw error
                if (failure == JarvisModelFailure.QUOTA) {
                    quotaCooldownUntil[model] = nowMs() + QUOTA_COOLDOWN_MS
                }
                lastFailure = error
                onRetry(model, failure.name)
            }
        }
        throw lastFailure ?: IllegalStateException("Jarvis models are cooling down after rate limits")
    }

    companion object {
        private const val QUOTA_COOLDOWN_MS = 60_000L
        private val casualPrompt = Regex(
            """(?:hi|hello|hey|good morning|good evening|thanks|thank you)(?:[ ,]+jarvis)?[.!?]*""",
            RegexOption.IGNORE_CASE
        )
        private val reasoningPrompt = Regex(
            """\b(?:analy[sz]e|architect|audit|compare|debug|diagnose|investigate|trade[- ]offs?|root cause|refactor|troubleshoot|workflow|automation|relay|coordinate|redesign|reshape|rearrange)\b|\b(?:then|afterwards)\b""",
            RegexOption.IGNORE_CASE
        )

        val routine = listOf(JarvisModel.LITE, JarvisModel.ALTERNATE_LITE, JarvisModel.BALANCED)
        val balanced = listOf(JarvisModel.BALANCED, JarvisModel.ALTERNATE_LITE, JarvisModel.LITE)
        val reasoning = listOf(JarvisModel.HYDROGEN, JarvisModel.REASONING, JarvisModel.BALANCED, JarvisModel.LITE)

        fun forCommand(prompt: String): List<JarvisModel> = when {
            casualPrompt.matches(prompt.trim()) -> routine
            prompt.length >= 240 || reasoningPrompt.containsMatchIn(prompt) -> reasoning
            else -> balanced
        }
    }
}
