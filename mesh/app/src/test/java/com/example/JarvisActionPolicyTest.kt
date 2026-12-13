package com.example

import com.example.ai.JarvisActionPolicy
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisActionPolicyTest {
    @Test
    fun modelGeneratedSideEffectsRequireAnOperatorAction() {
        for (action in listOf("SEND_MESSAGE", "CREATE_THREAD", "ADD_RULE", "ADD_WIDGET",
            "RELAY_BETWEEN_AGENTS", "BROADCAST_TO_ALL", "FOLLOW_UP_ON_AGENT", "UNKNOWN")) {
            assertFalse(action, JarvisActionPolicy.permits(action, autonomous = true))
            assertFalse(action, JarvisActionPolicy.permits(action, autonomous = false))
        }
    }

    @Test
    fun operatorCanEditAndUndoTheLiveBlueprint() {
        for (action in listOf("RESHAPE_APP", "ROLLBACK_BLUEPRINT")) {
            assertTrue(action, JarvisActionPolicy.permits(action, autonomous = false))
            assertFalse(action, JarvisActionPolicy.permits(action, autonomous = true))
        }
    }

    @Test
    fun autonomousPlansCanPingButCannotStartDiscoveryOrOpenSettings() {
        assertTrue(JarvisActionPolicy.permits("PING_NODES", autonomous = true))
        assertFalse(JarvisActionPolicy.permits("RUN_DISCOVERY", autonomous = true))
        assertFalse(JarvisActionPolicy.permits("OPEN_TAILSCALE", autonomous = true))
        assertTrue(JarvisActionPolicy.permits("RUN_DISCOVERY", autonomous = false))
    }
}
