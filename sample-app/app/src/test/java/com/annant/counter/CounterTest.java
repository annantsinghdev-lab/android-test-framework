package com.annant.counter;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

/** JVM unit tests: no device needed, run with ./gradlew test */
public class CounterTest {

    @Test
    public void startsAtZero() {
        assertEquals(0, new Counter().getValue());
    }

    @Test
    public void incrementAddsExactlyOne() {
        Counter c = new Counter();
        assertEquals(1, c.increment());
        assertEquals(2, c.increment());
    }

    @Test
    public void resetGoesToZero() {
        Counter c = new Counter();
        c.increment();
        c.reset();
        assertEquals(0, c.getValue());
    }
}
