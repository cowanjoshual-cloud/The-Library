package com.example.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.example.HermesMeshApp
import com.example.MainActivity
import com.example.R
import com.example.model.TransportStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch

class HermesMeshService : Service() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private lateinit var notificationManager: NotificationManager

    override fun onCreate() {
        super.onCreate()
        notificationManager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        createNotificationChannels()

        val initialNotification = buildStatusNotification("Initializing Tailscale mesh…")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                STATUS_NOTIFICATION_ID,
                initialNotification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
        } else {
            startForeground(STATUS_NOTIFICATION_ID, initialNotification)
        }

        val app = application as HermesMeshApp
        val repo = app.repository

        serviceScope.launch {
            combine(
                repo.transportStatus,
                repo.transportDetail,
                repo.runtimeStates,
                repo.agentSlots
            ) { status, detail, runtimes, slots ->
                val onlineCount = slots.count { slot ->
                    slot.isConfigured && runtimes[slot.slotIndex]?.isOnline == true
                }
                val workingCount = slots.count { slot ->
                    slot.isConfigured && runtimes[slot.slotIndex]?.isWorking == true
                }
                val prefix = when (status) {
                    TransportStatus.CONNECTED -> "Live"
                    TransportStatus.HOSTING -> "Phone Hub"
                    TransportStatus.CONNECTING -> "Connecting"
                    TransportStatus.ERROR -> "Link Issue"
                    TransportStatus.DISCONNECTED -> "Idle"
                }
                "$prefix · $onlineCount online · $workingCount working ($detail)"
            }.collect { summary ->
                notificationManager.notify(
                    STATUS_NOTIFICATION_ID,
                    buildStatusNotification(summary)
                )
            }
        }

        serviceScope.launch {
            repo.replyNotifications.collect { event ->
                if (!HermesMeshApp.isAppInForeground) {
                    postReplyNotification(event.sender, event.body)
                }
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        return START_STICKY
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        (application as HermesMeshApp).repository.stopHostingForBackgroundTimeout()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        serviceScope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val serviceChannel = NotificationChannel(
                CHANNEL_SERVICE,
                getString(R.string.notification_channel_service),
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Keeps Tailscale WebSocket or Phone Hub active in the background"
                setShowBadge(false)
            }
            val repliesChannel = NotificationChannel(
                CHANNEL_REPLIES,
                getString(R.string.notification_channel_replies),
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Alerts when a Hermes agent posts a reply"
            }
            notificationManager.createNotificationChannel(serviceChannel)
            notificationManager.createNotificationChannel(repliesChannel)
        }
    }

    private fun buildStatusNotification(summary: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )

        return NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(summary)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openIntent)
            .build()
    }

    private fun postReplyNotification(sender: String, body: String) {
        val openIntent = PendingIntent.getActivity(
            this,
            sender.hashCode(),
            Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val notification = NotificationCompat.Builder(this, CHANNEL_REPLIES)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle("$sender replied")
            .setContentText(body.take(160))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(400)))
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(openIntent)
            .build()

        notificationManager.notify(
            REPLY_NOTIFICATION_BASE_ID + (sender.hashCode() and 0xFF),
            notification
        )
    }

    companion object {
        const val CHANNEL_SERVICE = "hermes_mesh_service"
        const val CHANNEL_REPLIES = "hermes_mesh_replies"
        const val STATUS_NOTIFICATION_ID = 1001
        const val REPLY_NOTIFICATION_BASE_ID = 2000
        const val ACTION_STOP = "com.example.service.STOP_MESH_SERVICE"

        fun start(context: Context) {
            val intent = Intent(context, HermesMeshService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, HermesMeshService::class.java))
        }
    }
}
