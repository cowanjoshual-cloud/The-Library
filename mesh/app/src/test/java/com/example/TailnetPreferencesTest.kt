package com.example

import android.app.Application
import androidx.test.core.app.ApplicationProvider
import com.example.data.prefs.TailnetPreferences
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [34])
class TailnetPreferencesTest {
    @Test
    fun autonomousModeSurvivesReadingSettingsFromAnotherInstance() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        val preferences = TailnetPreferences(context)
        assertFalse(preferences.settings.first().jarvisAutonomousMode)
        preferences.updateSettings { it.copy(jarvisAutonomousMode = true) }
        assertTrue(TailnetPreferences(context).settings.first().jarvisAutonomousMode)
        preferences.updateSettings { it.copy(jarvisAutonomousMode = false) }
        assertFalse(TailnetPreferences(context).settings.first().jarvisAutonomousMode)
    }
}
