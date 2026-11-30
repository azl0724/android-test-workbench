package dev.workbench.fixture.reader;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

public class Reader extends Activity {
    private LinearLayout page;
    private boolean saved;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        saved = getPreferences(MODE_PRIVATE).getBoolean("saved", false);
        home();
    }

    private void screen(String name) {
        setTitle(name);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(32, 32, 32, 32);
        setContentView(page);
    }

    private void label(String text) {
        TextView item = new TextView(this);
        item.setText(text);
        page.addView(item);
    }

    private void button(String text, Runnable action) {
        Button item = new Button(this);
        item.setAllCaps(false);
        item.setText(text);
        item.setOnClickListener(v -> action.run());
        page.addView(item);
    }

    private void home() {
        screen("Reader");
        label("Reader home");
        button("Details", this::details);
        button("Help", () -> {
            if (!BuildConfig.PERSIST) {
                throw new IllegalStateException("Test fixture: help page initialization failed");
            }
            screen("Help");
            label("Reader guide");
            button("Home", this::home);
        });
        button("Library", this::library);
    }

    private void details() {
        screen("Book");
        label("Atlas");
        button("Save to library", () -> {
            saved = true;
            if (BuildConfig.PERSIST) {
                getPreferences(MODE_PRIVATE).edit().putBoolean("saved", true).commit();
            }
            label("Saved");
        });
        button("Library", this::library);
    }

    private void library() {
        screen("My books");
        label(saved ? "Atlas" : "Empty shelf");
        button("Home", this::home);
    }

    @Override public void onBackPressed() { home(); }
}
