package com.overfield.mobileserver;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;

public class MainActivity extends Activity {
    private static final String GAME_PKG = "com.Nekootan.kfkj.android";
    private static final String GAME_ACT = "com.qk.game.QuickPlayerActivity";

    private final Handler handler = new Handler(Looper.getMainLooper());
    private TextView statusView;
    private TextView logView;
    private ScrollView logScroll;
    private String lastLog = "";

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            refresh();
            handler.postDelayed(this, 1000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildUi();
        maybeRequestNotificationPermission();
        // 自动化测试用：am start ... --ez auto_start true
        if (getIntent() != null && getIntent().getBooleanExtra("auto_start", false)) {
            startServer();
        }
    }

    private int dp(int v) {
        return Math.round(getResources().getDisplayMetrics().density * v);
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(16), dp(16), dp(16), dp(12));
        root.setBackgroundColor(0xFF070B14);

        TextView title = new TextView(this);
        title.setText("开放空间 · 手机服务端");
        title.setTextSize(22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(0xFFEEF4FF);
        root.addView(title);

        statusView = new TextView(this);
        statusView.setText("未运行");
        statusView.setTextSize(17);
        statusView.setTypeface(Typeface.DEFAULT_BOLD);
        statusView.setPadding(0, dp(10), 0, dp(2));
        root.addView(statusView);

        TextView info = new TextView(this);
        info.setText("网关 127.0.0.1:11001（客户端连 127.0.0.2）\n"
                + "控制台 127.0.0.1:19999　·　使用前请先完全退出游戏");
        info.setTextSize(12);
        info.setTextColor(0xFF8FA3C0);
        info.setPadding(0, 0, 0, dp(8));
        root.addView(info);

        root.addView(buttonRow(
                button("启动服务", v -> startServer()),
                button("停止服务", v -> confirmStop())));

        root.addView(buttonRow(
                button("打开控制面板", v -> openPanel()),
                button("启动游戏", v -> confirmLaunchGame())));

        TextView logLabel = new TextView(this);
        logLabel.setText("运行日志");
        logLabel.setTextSize(13);
        logLabel.setTextColor(0xFFA7B9D4);
        logLabel.setPadding(0, dp(12), 0, dp(4));
        root.addView(logLabel);

        logScroll = new ScrollView(this);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        logScroll.setLayoutParams(lp);
        logScroll.setBackgroundColor(0xFF0B1220);

        logView = new TextView(this);
        logView.setText("（暂无日志）");
        logView.setTextSize(10);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextColor(0xFF9FB3CF);
        logView.setPadding(dp(8), dp(8), dp(8), dp(8));
        logView.setTextIsSelectable(true);
        logScroll.addView(logView, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(logScroll);

        setContentView(root);
    }

    private LinearLayout buttonRow(Button a, Button b) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.rightMargin = dp(6);
        row.addView(a, lp);
        LinearLayout.LayoutParams lp2 = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp2.leftMargin = dp(6);
        row.addView(b, lp2);
        row.setPadding(0, dp(4), 0, dp(2));
        return row;
    }

    private Button button(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setOnClickListener(l);
        return b;
    }

    private void startServer() {
        Intent i = new Intent(this, ServerService.class).setAction(ServerService.ACTION_START);
        if (Build.VERSION.SDK_INT >= 26) {
            startForegroundService(i);
        } else {
            startService(i);
        }
        Toast.makeText(this, "服务端启动中…", Toast.LENGTH_SHORT).show();
    }

    private void confirmStop() {
        new AlertDialog.Builder(this)
                .setTitle("停止服务端")
                .setMessage("停止会关闭服务端进程，正在游戏的客户端会断线。\n确定停止吗？")
                .setNegativeButton("取消", null)
                .setPositiveButton("停止", (d, w) -> {
                    Intent i = new Intent(this, ServerService.class)
                            .setAction(ServerService.ACTION_STOP);
                    startService(i);
                })
                .show();
    }

    private void openPanel() {
        String status = readStatus();
        if (!ServerService.isServiceRunning() || status == null
                || !status.contains("running")) {
            Toast.makeText(this, "服务端尚未运行", Toast.LENGTH_SHORT).show();
            return;
        }
        startActivity(new Intent(this, PanelActivity.class));
    }

    private void confirmLaunchGame() {
        boolean up = "running".equals(readStatus()) && ServerService.isServiceRunning();
        String msg = up
                ? "请确认游戏已完全退出（从最近任务中划掉）。\n\n"
                  + "手机服务端已占用 11001，游戏内嵌网关会自动让位，"
                  + "调度/登录/资源仍由游戏本地提供。"
                : "服务端尚未运行，游戏将使用其内嵌离线服务端。\n\n"
                  + "如要使用手机服务端，请先启动服务端再启动游戏。";
        new AlertDialog.Builder(this)
                .setTitle("启动游戏")
                .setMessage(msg)
                .setNegativeButton("取消", null)
                .setPositiveButton("启动", (d, w) -> launchGame())
                .show();
    }

    private void launchGame() {
        Intent i = new Intent();
        i.setClassName(GAME_PKG, GAME_ACT);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            startActivity(i);
        } catch (Throwable t) {
            Toast.makeText(this, "启动失败：" + t, Toast.LENGTH_LONG).show();
        }
    }

    private void maybeRequestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
    }

    private void refresh() {
        String raw = readStatus();
        boolean svc = ServerService.isServiceRunning();
        String display;
        int color;

        if (!svc) {
            display = "未运行";
            color = 0xFF8FA3C0;
        } else if (raw == null || raw.isEmpty() || "stopped".equals(raw)) {
            display = "启动中…";
            color = 0xFFFFD166;
        } else if ("running".equals(raw)) {
            display = "运行中 · 127.0.0.1:11001";
            color = 0xFF63E6BE;
        } else if (raw.startsWith("error")) {
            display = raw;
            color = 0xFFFF7B72;
        } else {
            display = raw;
            color = 0xFFFFD166;
        }
        statusView.setText(display);
        statusView.setTextColor(color);

        String log = tail(new File(getFilesDir(), "server.log"), 48 * 1024);
        if (log == null || log.isEmpty()) {
            log = "（暂无日志）";
        }
        if (!log.equals(lastLog)) {
            boolean nearBottom = isNearBottom();
            lastLog = log;
            logView.setText(log);
            if (nearBottom) {
                logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
            }
        }
    }

    private boolean isNearBottom() {
        View child = logScroll.getChildAt(0);
        if (child == null) {
            return true;
        }
        return child.getBottom() - (logScroll.getScrollY() + logScroll.getHeight()) < dp(48);
    }

    private String readStatus() {
        File f = new File(getFilesDir(), "server_status.txt");
        if (!f.isFile()) {
            return null;
        }
        try (FileInputStream in = new FileInputStream(f)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                bos.write(buf, 0, n);
            }
            return new String(bos.toByteArray(), StandardCharsets.UTF_8).trim();
        } catch (Throwable t) {
            return null;
        }
    }

    private String tail(File f, int maxBytes) {
        if (!f.isFile()) {
            return null;
        }
        try (RandomAccessFile raf = new RandomAccessFile(f, "r")) {
            long len = raf.length();
            long start = Math.max(0, len - maxBytes);
            raf.seek(start);
            byte[] b = new byte[(int) (len - start)];
            raf.readFully(b);
            return new String(b, StandardCharsets.UTF_8);
        } catch (Throwable t) {
            return null;
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        handler.removeCallbacks(ticker);
        handler.post(ticker);
    }

    @Override
    protected void onPause() {
        handler.removeCallbacks(ticker);
        super.onPause();
    }
}
