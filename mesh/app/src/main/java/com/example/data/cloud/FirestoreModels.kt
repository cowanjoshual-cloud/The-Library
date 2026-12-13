package com.example.data.cloud

import androidx.annotation.Keep
import com.example.model.LayoutDensity
import com.example.model.LiveBlueprintState
import com.example.model.ThreadMode
import com.google.firebase.Timestamp
import com.google.firebase.firestore.DocumentId
import com.google.firebase.firestore.IgnoreExtraProperties
import com.google.firebase.firestore.ServerTimestamp

@Keep
@IgnoreExtraProperties
data class UserProfileCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val operatorName: String = "Josh",
    val voiceEnabled: Boolean = true,
    val jarvisAutoBoot: Boolean = true,
    @ServerTimestamp val createdAt: Timestamp? = null,
    @ServerTimestamp val updatedAt: Timestamp? = null
)

@Keep
@IgnoreExtraProperties
data class AgentSlotCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val slotIndex: Int = 1,
    val nickname: String = "",
    val tailscaleIp: String = "",
    val deviceLabel: String = "",
    val modelName: String = "upstage/solar-mini4:free",
    val colorIndex: Int = 0,
    @ServerTimestamp val createdAt: Timestamp? = null,
    @ServerTimestamp val updatedAt: Timestamp? = null
)

@Keep
@IgnoreExtraProperties
data class MeshThreadCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val title: String = "All Hands on Deck",
    val mode: String = ThreadMode.ALL_HANDS.name,
    val participants: List<String> = emptyList(),
    val autoRelayTurns: Int = 0,
    val paused: Boolean = false,
    @ServerTimestamp val createdAt: Timestamp? = null,
    @ServerTimestamp val updatedAt: Timestamp? = null
) {
    fun resolvedMode(): ThreadMode =
        ThreadMode.entries.firstOrNull { it.name == mode } ?: ThreadMode.ALL_HANDS
}

@Keep
@IgnoreExtraProperties
data class MeshMessageCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val threadId: String = "",
    val sender: String = "",
    val target: String = "@all",
    val body: String = "",
    val messageType: String = "CHAT",
    val fromMe: Boolean = false,
    val timestampMs: Long = 0L,
    @ServerTimestamp val createdAt: Timestamp? = null
)

@Keep
@IgnoreExtraProperties
data class AppBlueprintCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val themeName: String = "Obsidian Jarvis",
    val primaryHex: String = "#7AA2F7",
    val backgroundHex: String = "#0F0F14",
    val surfaceHex: String = "#1A1A24",
    val accentHex: String = "#73DACA",
    val layoutDensity: String = LayoutDensity.BALANCED.name,
    val cornerRadiusDp: Int = 14,
    val fontScale: Double = 1.0,
    val tabOrder: List<String> = listOf("MESH", "NODES", "FORGE"),
    val showTelemetryBar: Boolean = true,
    val showJarvisOrb: Boolean = true,
    val jarvisPersona: String = LiveBlueprintState().jarvisPersona,
    val jarvisVoiceRate: Double = 1.04,
    val jarvisVoicePitch: Double = 0.90,
    @ServerTimestamp val createdAt: Timestamp? = null,
    @ServerTimestamp val updatedAt: Timestamp? = null
) {
    fun toDomain(): LiveBlueprintState = LiveBlueprintState(
        themeName = themeName.ifBlank { "Obsidian Jarvis" },
        primaryHex = primaryHex.ifBlank { "#7AA2F7" },
        backgroundHex = backgroundHex.ifBlank { "#0F0F14" },
        surfaceHex = surfaceHex.ifBlank { "#1A1A24" },
        accentHex = accentHex.ifBlank { "#73DACA" },
        layoutDensity = LayoutDensity.entries.firstOrNull { it.name == layoutDensity }
            ?: LayoutDensity.BALANCED,
        cornerRadiusDp = cornerRadiusDp.coerceIn(0, 32),
        fontScale = fontScale.toFloat().coerceIn(0.8f, 1.5f),
        tabOrder = tabOrder.ifEmpty { listOf("MESH", "NODES", "FORGE") },
        showTelemetryBar = showTelemetryBar,
        showJarvisOrb = showJarvisOrb,
        jarvisPersona = jarvisPersona.ifBlank { LiveBlueprintState().jarvisPersona },
        jarvisVoiceRate = jarvisVoiceRate.toFloat().coerceIn(0.5f, 2.0f),
        jarvisVoicePitch = jarvisVoicePitch.toFloat().coerceIn(0.5f, 2.0f)
    )
}

@Keep
@IgnoreExtraProperties
data class DynamicRuleCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val name: String = "",
    val triggerType: String = "ON_KEYWORD",
    val triggerFilter: String = "",
    val actionType: String = "FORWARD_TO_AGENT",
    val actionTarget: String = "",
    val actionPayload: String = "",
    val enabled: Boolean = true,
    @ServerTimestamp val createdAt: Timestamp? = null,
    @ServerTimestamp val updatedAt: Timestamp? = null
)

@Keep
@IgnoreExtraProperties
data class DynamicWidgetCloud(
    @DocumentId val id: String = "",
    val userId: String = "",
    val title: String = "",
    val widgetType: String = "QUICK_PROMPT",
    val targetAgent: String = "@all",
    val commandText: String = "",
    val accentHex: String = "#7AA2F7",
    val orderIndex: Int = 0,
    @ServerTimestamp val createdAt: Timestamp? = null,
    @ServerTimestamp val updatedAt: Timestamp? = null
)
