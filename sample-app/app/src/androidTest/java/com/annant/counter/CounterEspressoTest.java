package com.annant.counter;

import static androidx.test.espresso.Espresso.onView;
import static androidx.test.espresso.action.ViewActions.click;
import static androidx.test.espresso.assertion.ViewAssertions.matches;
import static androidx.test.espresso.matcher.ViewMatchers.withId;
import static androidx.test.espresso.matcher.ViewMatchers.withText;

import androidx.test.ext.junit.rules.ActivityScenarioRule;
import androidx.test.ext.junit.runners.AndroidJUnit4;

import org.junit.Rule;
import org.junit.Test;
import org.junit.runner.RunWith;

/**
 * Espresso tests run INSIDE the app process on the device. Espresso waits
 * automatically until the UI thread is idle before each action/check, so
 * there are no sleeps here.
 */
@RunWith(AndroidJUnit4.class)
public class CounterEspressoTest {

    // Launches MainActivity before each test and closes it after.
    @Rule
    public ActivityScenarioRule<MainActivity> rule = new ActivityScenarioRule<>(MainActivity.class);

    @Test
    public void startsAtZero() {
        onView(withId(R.id.counter_text)).check(matches(withText("0")));
    }

    @Test
    public void incrementsOnClick() {
        onView(withId(R.id.increment_button)).perform(click());
        onView(withId(R.id.counter_text)).check(matches(withText("1")));
    }

    @Test
    public void resetGoesBackToZero() {
        onView(withId(R.id.increment_button)).perform(click());
        onView(withId(R.id.increment_button)).perform(click());
        onView(withId(R.id.counter_text)).check(matches(withText("2")));
        onView(withId(R.id.reset_button)).perform(click());
        onView(withId(R.id.counter_text)).check(matches(withText("0")));
    }
}
