package com.example.ai

internal object JarvisActionPolicy {
    private val statusActions = setOf("NONE", "PING_NODES", "GATHER_AND_REPORT")
    private val requestedActions = setOf("RUN_DISCOVERY", "OPEN_TAILSCALE", "RESHAPE_APP", "ROLLBACK_BLUEPRINT")

    fun permits(action: String, autonomous: Boolean): Boolean =
        action in statusActions || (!autonomous && action in requestedActions)
}
