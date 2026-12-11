package com.annant.counter;

/**
 * Pure logic, no Android classes: can be unit-tested on the JVM in milliseconds.
 * (Separating logic from UI is what makes code testable.)
 */
public class Counter {
    private int value = 0;

    public int increment() {
        value = value + 1;
        return value;
    }

    public void reset() {
        value = 0;
    }

    public int getValue() {
        return value;
    }
}
