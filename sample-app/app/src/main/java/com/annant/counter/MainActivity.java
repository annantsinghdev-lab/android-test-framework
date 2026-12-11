package com.annant.counter;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.TextView;

/** One screen: a number, an "Add one" button and a "Reset" button. */
public class MainActivity extends Activity {
    private final Counter counter = new Counter();
    private TextView counterText;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        counterText = findViewById(R.id.counter_text);
        Button increment = findViewById(R.id.increment_button);
        Button reset = findViewById(R.id.reset_button);

        increment.setOnClickListener(v -> show(counter.increment()));
        reset.setOnClickListener(v -> {
            counter.reset();
            show(counter.getValue());
        });
        show(counter.getValue());
    }

    private void show(int value) {
        counterText.setText(String.valueOf(value));
    }
}
