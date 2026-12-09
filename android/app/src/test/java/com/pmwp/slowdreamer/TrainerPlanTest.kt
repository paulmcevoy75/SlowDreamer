package com.pmwp.slowdreamer

import com.pmwp.slowdreamer.core.TrainerPlan
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The phone's Trainer plans match Windows' (sdtest t172; owner, 21 Nov 2026). */
class TrainerPlanTest {
    @Test
    fun intervalsInTheOwnersOrder() {
        assertEquals(listOf(5, 7, 3, 4, 6, 2, 1, 9, 8, 11, 10), TrainerPlan.INTERVALS.map { it.second })
        assertEquals("Circle of fifths (up in 4ths)", TrainerPlan.INTERVALS[0].first)
    }

    @Test
    fun keyCycles() {
        val fourths = TrainerPlan.keyCycle(5)
        assertEquals(12, fourths.size)
        assertEquals((0 until 12).toList(), fourths.map { Math.floorMod(it, 12) }.sorted())
        assertTrue(fourths.all { it in -6..5 })
        assertEquals(listOf(0, 3, -6, -3), TrainerPlan.keyCycle(3))
        assertEquals(listOf(0, 4, -4), TrainerPlan.keyCycle(4))
        assertEquals(listOf(0, -6), TrainerPlan.keyCycle(6))
        assertEquals(6, TrainerPlan.keyCycle(2).size)
        assertEquals(listOf(0, 0, 5, 5), TrainerPlan.keyPlan(5, 2).take(4))
        assertTrue(TrainerPlan.keyName(5).startsWith("F"))
        assertTrue(TrainerPlan.keyName(-2, -2).startsWith("A♭"))
    }

    @Test
    fun steppedPlan() {
        val settings = TrainerPlan.Settings(TrainerPlan.STEPPED, start = 60.0, target = 120.0, reference = 120.0, repeats = 1, step = 20.0)
        val (repeats, _) = TrainerPlan.plan(settings, 4.0)
        assertEquals(listOf(60.0, 80.0, 100.0, 120.0), repeats.map { it.value })
        assertEquals(8.0 / 60, repeats[0].to, 1e-9)  // 4 s at half speed
    }

    @Test
    fun curveIsTheDefaultAndFastestAtFirst() {
        val settings = TrainerPlan.Settings(start = 72.0, target = 120.0, reference = 120.0)
        assertEquals(TrainerPlan.CURVE, settings.mode)
        assertEquals(5.0, settings.minutes, 0.0)
        val (repeats, curve) = TrainerPlan.plan(settings, 10.0)
        assertTrue(repeats.size > 10)
        assertTrue(repeats.last().to >= 5.0)
        val first = repeats[1].value - repeats[0].value
        val late = repeats.last().value - repeats[repeats.size - 2].value
        assertTrue(first > 3 * late)
        assertEquals(120.0, curve.last().second, 1e-9)
    }
}
