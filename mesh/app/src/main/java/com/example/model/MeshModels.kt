package com.example.model

import com.squareup.moshi.JsonClass

enum class ConnectionMode {
    CLIENT,
    PHONE_HUB
}

enum class TransportStatus {
    DISCONNECTED,
    CONNECTING,
    CONNECTED,
    HOSTING,
    ERROR
}

enum class MessageType {
    CHAT,
    REPLY,
    PRESENCE,
    SYSTEM,
    JARVIS,
    AGENT_DM
}

const val PUBLIC_ROOM_THREAD_ID = "all_hands"

enum class ThreadMode {
    ALL_HANDS,
    MULTI_SELECT,
    AGENT_DM,
    JARVIS
}

enum class LayoutDensity {
    COMPACT,
    BALANCED,
    SPACIOUS
}

enum class PingSource {
    NONE,
    TCP_PROBE,
    ICMP_REACHABLE,
    WS_PRESENCE
}

enum class BootStepStatus {
    PENDING,
    RUNNING,
    SUCCESS,
    WARNING
}

data class BootStepEvent(
    val id: String,
    val title: String,
    val detail: String,
    val status: BootStepStatus,
    val timestampMs: Long = System.currentTimeMillis()
)

@JsonClass(generateAdapter = true)
data class WirePacket(
    val type: String? = null,
    val sender: String? = null,
    val target: String? = null,
    val body: String? = null,
    val host: String? = null,
    val name: String? = null,
    val id: String? = null,
    val ts: Long? = null,
    val state: String? = null,
    val threadId: String? = null,
    val participants: List<String>? = null,
    val contextMode: String? = null,
    val replyTo: String? = null,
    val deviceLabel: String? = null,
    val resetContext: Boolean? = null,
    val direct: Boolean = false,
    val online: Boolean? = null,
    @com.squareup.moshi.Json(name = "to_node") val toNode: String? = null,
    @com.squareup.moshi.Json(name = "from_node") val fromNode: String? = null
)

@JsonClass(generateAdapter = true)
data class HistoryResponse(
    val messages: List<WirePacket> = emptyList(),
    val count: Int = 0
)

data class TailscaleLinkState(
    val isVpnActive: Boolean = false,
    val tailscaleIpv4: String? = null,
    val tailscaleIpv6: String? = null,
    val interfaceName: String? = null,
    val magicDnsDomain: String? = null,
    val isTailscaleInstalled: Boolean = false
)

data class AgentRuntimeState(
    val slotIndex: Int,
    val isOnline: Boolean = false,
    val pingMs: Long? = null,
    val lastPingAt: Long? = null,
    val pingSource: PingSource = PingSource.NONE,
    val isWorking: Boolean = false,
    val workingStartedAt: Long? = null,
    val activePromptPreview: String? = null,
    val lastSeenHost: String? = null
)

data class DiscoveredAgent(
    val name: String,
    val host: String,
    val lastSeenAt: Long,
    val deviceLabel: String = "",
    val hasHermesBridge: Boolean = false
)

data class TailnetSettings(
    val connectionMode: ConnectionMode = ConnectionMode.PHONE_HUB,
    val operatorName: String = "Josh",
    val hubHost: String = "",
    val hubToken: String = "",
    val roomClientToken: String = "",
    val httpPort: Int = 8123,
    val wsPort: Int = 8124,
    val pingIntervalSec: Int = 15,
    val backgroundServiceEnabled: Boolean = true,
    val notificationsEnabled: Boolean = true,
    val voiceEnabled: Boolean = true,
    val jarvisAutoBoot: Boolean = true,
    val jarvisAutonomousMode: Boolean = false,
    val setupCompleted: Boolean = false,
    val tailscaleApiKey: String = "",
    val jarvisVoiceName: String = "Charon"
)

data class LiveBlueprintState(
    val themeName: String = "Obsidian Jarvis",
    val primaryHex: String = "#7AA2F7",
    val backgroundHex: String = "#0F0F14",
    val surfaceHex: String = "#1A1A24",
    val accentHex: String = "#73DACA",
    val layoutDensity: LayoutDensity = LayoutDensity.BALANCED,
    val cornerRadiusDp: Int = 14,
    val fontScale: Float = 1.0f,
    val tabOrder: List<String> = listOf("MESH", "NODES", "FORGE"),
    val showTelemetryBar: Boolean = true,
    val showJarvisOrb: Boolean = true,
    val jarvisPersona: String = "You are Jarvis, an articulate, composed AI orchestrator managing the user's Tailscale Hermes mesh (ThinkStation P920, laptops, and mobile hub). Be concise, insightful, and proactive.",
    val jarvisVoiceName: String = "Charon",
    val jarvisVoiceRate: Float = 1.04f,
    val jarvisVoicePitch: Float = 0.90f
)

data class BlueprintSnapshotEntry(
    val id: String,
    val label: String,
    val blueprint: LiveBlueprintState,
    val timestampMs: Long = System.currentTimeMillis()
)
