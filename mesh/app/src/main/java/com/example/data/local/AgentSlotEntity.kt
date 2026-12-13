package com.example.data.local

import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "agent_slots")
data class AgentSlotEntity(
    @PrimaryKey val slotIndex: Int,
    val nickname: String = "",
    val tailscaleIp: String = "",
    val modelName: String = "upstage/solar-mini4:free",
    val colorIndex: Int = (slotIndex - 1) % 7,
    val lastSeenAt: Long = 0L
) {
    val isConfigured: Boolean
        get() = nickname.isNotBlank() || tailscaleIp.isNotBlank()
}
