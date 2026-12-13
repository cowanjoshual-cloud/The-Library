package com.example.data.local

import androidx.room.Entity
import androidx.room.PrimaryKey
import com.example.model.MessageType

@Entity(tableName = "chat_messages")
data class ChatMessageEntity(
    @PrimaryKey val id: String,
    val sender: String,
    val target: String,
    val body: String,
    val messageType: String = MessageType.CHAT.name,
    val timestampMs: Long = System.currentTimeMillis(),
    val isFromMe: Boolean = false,
    val threadId: String? = null
)
