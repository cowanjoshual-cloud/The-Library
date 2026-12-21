package com.example.ai

import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.TimeoutCancellationException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisModelRouterTest {
    private class QuotaFailure : IllegalStateException()

    private fun router(nowMs: () -> Long = { 0L }) = JarvisModelRouter(nowMs, {
        when (it) {
            is QuotaFailure -> JarvisModelFailure.QUOTA
            is UnusableJarvisResponse -> JarvisModelFailure.RETRYABLE
            else -> JarvisModelFailure.FATAL
        }
    })

    @Test
    fun selectsModelsByRequestComplexity() {
        assertEquals(JarvisModelRouter.routine, JarvisModelRouter.forCommand("Hello, Jarvis!"))
        assertEquals(JarvisModelRouter.balanced, JarvisModelRouter.forCommand("Ping PrimaryNode"))
        assertEquals(JarvisModelRouter.reasoning, JarvisModelRouter.forCommand("Compare the logs"))
        assertEquals(JarvisModelRouter.reasoning, JarvisModelRouter.forCommand("x".repeat(240)))
    }

    @Test
    fun quotaFailureSkipsModelAcrossRequestsUntilCooldownExpires() = runTest {
        var now = 0L
        val router = router { now }
        val attempted = mutableListOf<JarvisModel>()
        val result = router.generate(JarvisModelRouter.reasoning) {
            attempted += it
            if (it == JarvisModel.HYDROGEN) throw QuotaFailure()
            it
        }
        assertEquals(listOf(JarvisModel.HYDROGEN, JarvisModel.REASONING), attempted)
        assertEquals(JarvisModel.REASONING, result)
        assertEquals(JarvisModel.REASONING, router.generate(JarvisModelRouter.reasoning) { it })
        now += 60_000
        assertEquals(JarvisModel.HYDROGEN, router.generate(JarvisModelRouter.reasoning) { it })
    }

    @Test
    fun timeoutAndInvalidResponseFallBackToLite() = runTest {
        val attempted = mutableListOf<JarvisModel>()
        val result = router().generate(JarvisModelRouter.reasoning) {
            attempted += it
            when (it) {
                JarvisModel.HYDROGEN -> delay(it.timeoutMs + 1)
                JarvisModel.REASONING, JarvisModel.BALANCED -> throw UnusableJarvisResponse("Invalid response")
                JarvisModel.LITE, JarvisModel.ALTERNATE_LITE -> Unit
            }
            it
        }
        assertEquals(JarvisModelRouter.reasoning, attempted)
        assertEquals(JarvisModel.LITE, result)
    }

    @Test
    fun fatalFailureAndOuterCancellationDoNotFallBack() = runTest {
        val attempted = mutableListOf<JarvisModel>()
        val router = router()
        val fatal = IllegalArgumentException("Configuration problem")
        val failure = runCatching {
            router.generate<Unit>(JarvisModelRouter.reasoning) {
                attempted += it
                throw fatal
            }
        }.exceptionOrNull()
        assertTrue(failure is IllegalArgumentException)
        assertEquals(fatal.message, failure?.message)
        assertEquals(listOf(JarvisModel.HYDROGEN), attempted)

        attempted.clear()
        val cancellation = runCatching {
            withTimeout(1) {
                router.generate(JarvisModelRouter.reasoning) {
                    attempted += it
                    delay(100)
                }
            }
        }.exceptionOrNull()
        assertTrue(cancellation is TimeoutCancellationException)
        assertEquals(listOf(JarvisModel.HYDROGEN), attempted)
    }
}
