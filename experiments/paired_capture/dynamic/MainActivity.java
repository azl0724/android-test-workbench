package dev.workbench.fixture.probev03;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.Locale;

/**
 * Temporary build of the permission-free Probe. One changing label, one
 * stable navigation candidate. No storage, networking or real actions.
 */
public final class MainActivity extends Activity {
    private TextView label;
    private int tick;
    private final Runnable next = new Runnable() {
        @Override public void run() {
            label.setText(String.format(Locale.ROOT, "Sample %06d", ++tick));
            label.postDelayed(this, 2000L);
        }
    };

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        label = new TextView(this);
        label.setId(R.id.status);
        label.setTextSize(24);
        content.addView(label);
        Button entry = new Button(this);
        entry.setAllCaps(false);
        entry.setText("Details");
        entry.setClickable(true);
        content.addView(entry);
        setContentView(content);
    }

    @Override protected void onResume() {
        super.onResume();
        next.run();
    }

    @Override protected void onPause() {
        label.removeCallbacks(next);
        super.onPause();
    }
}
