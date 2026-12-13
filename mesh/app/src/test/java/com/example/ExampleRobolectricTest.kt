package com.example

import android.content.Context
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performScrollToNode
import androidx.test.core.app.ApplicationProvider
import com.example.data.local.AgentSlotEntity
import com.example.model.AgentRuntimeState
import com.example.model.PingSource
import com.example.model.WirePacket
import com.example.ui.MeshUiState
import com.example.ui.screens.AgentManagerScreen
import com.example.ui.theme.HermesMeshTheme
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class ExampleRobolectricTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    @Test
    fun `app name matches The Library`() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appName = context.getString(R.string.app_name)
        assertEquals("The Library", appName)
    }

    @Test
    fun `wire packet serializes and parses bridge and server formats`() {
        val moshi = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()
        val adapter = moshi.adapter(WirePacket::class.java)

        val presenceJson = """{"type":"presence","name":"hermes-alpha","host":"mac-studio"}"""
        val presence = adapter.fromJson(presenceJson)
        assertNotNull(presence)
        assertEquals("presence", presence?.type)
        assertEquals("hermes-alpha", presence?.name)

        val replyJson = """{"type":"reply","sender":"hermes-alpha","target":"@all","body":"Done","ts":1733240000}"""
        val reply = adapter.fromJson(replyJson)
        assertNotNull(reply)
        assertEquals("reply", reply?.type)
        assertEquals("hermes-alpha", reply?.sender)
        assertEquals("Done", reply?.body)
    }

    @Test
    fun `agents tab displays 7 agents and online status`() {
        val slots = (1..7).map { idx ->
            AgentSlotEntity(
                slotIndex = idx,
                nickname = "hermes-$idx",
                tailscaleIp = "100.64.0.$idx"
            )
        }
        val runtimes = mapOf(
            1 to AgentRuntimeState(
                slotIndex = 1,
                isOnline = true,
                pingSource = PingSource.WS_PRESENCE,
                isWorking = false
            )
        )

        composeTestRule.setContent {
            HermesMeshTheme {
                AgentManagerScreen(
                    state = MeshUiState(
                        agentSlots = slots,
                        runtimeStates = runtimes
                    ),
                    onAddHermes = { _, _ -> true },
                    onSaveSlot = { _, _, _, _ -> },
                    onClearSlot = {},
                    onMessageAgent = {},
                    onAutoFind = {},
                    buildBridgeCommand = { nick, _ -> "python3 bridge.py $nick" },
                    onShowToast = {}
                )
            }
        }

        composeTestRule.waitForIdle()
        composeTestRule.onNodeWithTag("add_hermes_button").assertIsDisplayed()
        composeTestRule.onNodeWithTag("agent_status_1", useUnmergedTree = true).assertIsDisplayed()
        composeTestRule.onNodeWithTag("agent_card_1").assertTextContains("Online")
        composeTestRule.onNodeWithTag("agent_list")
            .performScrollToNode(hasTestTag("agent_card_7"))
        composeTestRule.onNodeWithTag("agent_card_7").assertIsDisplayed()
    }

    @Test
    fun `agents tab displays busy indicator when agent is working`() {
        val slots = listOf(
            AgentSlotEntity(slotIndex = 1, nickname = "hermes-1", tailscaleIp = "100.64.0.1")
        )
        val runtimes = mapOf(
            1 to AgentRuntimeState(
                slotIndex = 1,
                isOnline = true,
                pingSource = PingSource.WS_PRESENCE,
                isWorking = true,
                workingStartedAt = System.currentTimeMillis() - 2000L,
                activePromptPreview = "Checking files"
            )
        )

        composeTestRule.mainClock.autoAdvance = false
        composeTestRule.setContent {
            HermesMeshTheme {
                AgentManagerScreen(
                    state = MeshUiState(
                        agentSlots = slots,
                        runtimeStates = runtimes
                    ),
                    onAddHermes = { _, _ -> true },
                    onSaveSlot = { _, _, _, _ -> },
                    onClearSlot = {},
                    onMessageAgent = {},
                    onAutoFind = {},
                    buildBridgeCommand = { nick, _ -> "python3 bridge.py $nick" },
                    onShowToast = {}
                )
            }
        }

        composeTestRule.mainClock.advanceTimeBy(100)
        composeTestRule.onNodeWithTag("agent_status_1", useUnmergedTree = true).assertIsDisplayed()
        composeTestRule.onNodeWithTag("agent_card_1").assertTextContains("Working")
    }
}
