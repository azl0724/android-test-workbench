package dev.workbench.fixture.cloneprobe;

import android.app.Activity;
import android.os.Bundle;
import android.text.InputType;
import android.util.AtomicFile;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

public final class MainActivity extends Activity {
    private static final String PROCESS = UUID.randomUUID().toString().replace("-", "");
    private static final String TOKEN = "ATW[0-9a-f]{16}";
    private AtomicFile file;
    private TextView marker, status;
    private EditText input;
    private Button save, clear;

    private TextView text(LinearLayout layout, int id, String value) {
        TextView field = new TextView(this);
        field.setId(id);
        field.setText(value);
        layout.addView(field);
        return field;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        file = new AtomicFile(new File(getNoBackupFilesDir(), "marker"));
        ScrollView scroll = new ScrollView(this);
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        scroll.addView(body);
        text(body, R.id.process_id, PROCESS);
        marker = text(body, R.id.marker, readMarker());
        status = text(body, R.id.status, "READY");
        input = new EditText(this);
        input.setId(R.id.input);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        input.setSaveEnabled(false);
        body.addView(input);
        save = new Button(this);
        save.setId(R.id.save);
        save.setAllCaps(false);
        save.setText("Save");
        save.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View view) {
                persist(input.getText().toString());
            }
        });
        body.addView(save);
        clear = new Button(this);
        clear.setId(R.id.clear_marker);
        clear.setAllCaps(false);
        clear.setText("Clear matching test marker");
        clear.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View view) {
                clearMatching(input.getText().toString());
            }
        });
        body.addView(clear);
        refresh(readMarker());
        setContentView(scroll);
    }

    @Override protected void onResume() {
        super.onResume();
        refresh(readMarker());
    }

    private void refresh(String value) {
        marker.setText(value);
        save.setEnabled("EMPTY".equals(value));
        clear.setEnabled("READY".contentEquals(status.getText()) && value.matches(TOKEN));
        if ("ERROR".equals(value)) status.setText("ERROR");
    }

    // Only a fresh launch can clear a marker. The operator must supply the
    // exact value from the original write receipt, never a wildcard or a path.
    private void clearMatching(String expected) {
        if (!MarkerGuard.matches(status.getText().toString(), expected,
                marker.getText().toString(), readMarker())) {
            status.setText("MISMATCH");
            clear.setEnabled(false);
            return;
        }
        try {
            file.delete();
            input.setText("");
            String actual = readMarker();
            status.setText("EMPTY".equals(actual) ? "CLEARED" : "ERROR");
            refresh(actual);
        } catch (SecurityException failure) {
            status.setText("ERROR");
            clear.setEnabled(false);
        }
    }

    private String readMarker() {
        try {
            String value = new String(file.readFully(), StandardCharsets.US_ASCII);
            return value.matches(TOKEN) ? value : "ERROR";
        } catch (java.io.FileNotFoundException missing) {
            File base = file.getBaseFile();
            return !base.exists() && base.getParentFile().canRead() ? "EMPTY" : "ERROR";
        } catch (IOException | SecurityException failure) {
            return "ERROR";
        }
    }

    // Single UI thread. Never replace an existing marker, even on a repeated click.
    private void persist(String value) {
        if (!value.matches(TOKEN)) {
            status.setText("INVALID");
            return;
        }
        String current = readMarker();
        if (!"EMPTY".equals(current)) {
            refresh(current);
            status.setText("ERROR");
            return;
        }
        FileOutputStream stream = null;
        try {
            stream = file.startWrite();
            stream.write(value.getBytes(StandardCharsets.US_ASCII));
            stream.getFD().sync();
            file.finishWrite(stream);
        } catch (IOException | SecurityException failure) {
            if (stream != null) file.failWrite(stream);
            refresh(readMarker());
            status.setText("ERROR");
            return;
        }
        String actual = readMarker();
        status.setText(value.equals(actual) ? "SAVED" : "ERROR");
        refresh(actual);
    }
}
