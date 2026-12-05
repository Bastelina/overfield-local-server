package com.overfield.mobileserver;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

public class ServerService extends Service {
    public static final String ACTION_START = "com.overfield.mobileserver.action.START";
    public static final String ACTION_STOP = "com.overfield.mobileserver.action.STOP";

    private static final String TAG = "OverFieldServer";
    private static final String CHANNEL_ID = "server";
    private static final int NOTIF_ID = 1001;

    private static volatile boolean serviceRunning = false;

    private PowerManager.WakeLock wakeLock;
    private Thread pyThread;

    public static boolean isServiceRunning() {
        return serviceRunning;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        serviceRunning = true;
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : ACTION_START;
        if (ACTION_STOP.equals(action)) {
            shutdown();
            return START_NOT_STICKY;
        }

        startForeground(NOTIF_ID, buildNotification("正在启动服务端…"));
        acquireWakeLock();
        // 允许在启动失败（例如游戏还占着 11001）后，关掉游戏再点一次启动
        if (pyThread == null || !pyThread.isAlive()) {
            pyThread = new Thread(this::startPython, "overfield-python");
            pyThread.start();
        }
        return START_NOT_STICKY;
    }

    private void startPython() {
        try {
            File filesDir = getFilesDir();
            File payload = new File(filesDir, "server_payload.zip");
            copyAsset("server_payload.zip", payload);

            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(getApplicationContext()));
            }
            Python.getInstance().getModule("mobile_launcher")
                    .callAttr("start", filesDir.getAbsolutePath(), payload.getAbsolutePath());
            updateNotification("运行中 · 网关 127.0.0.1:11001");
        } catch (Throwable t) {
            Log.e(TAG, "python start failed", t);
            appendLog("===== JAVA ERROR =====\n" + Log.getStackTraceString(t));
            writeStatus("error: 启动失败：" + t);
            updateNotification("启动失败，打开 App 查看日志");
        }
    }

    private void shutdown() {
        writeStatus("stopped");
        releaseWakeLock();
        try {
            stopForeground(true);
        } catch (Throwable ignored) {
        }
        stopSelf();
        // Python 服务端线程阻塞在 asyncio 事件循环里，直接结束本进程最干净。
        // 本 App 的 Activity 与服务在同一进程，停止后界面会关闭，属预期行为。
        new Thread(() -> {
            try {
                Thread.sleep(250);
            } catch (InterruptedException ignored) {
            }
            android.os.Process.killProcess(android.os.Process.myPid());
        }, "shutdown").start();
    }

    private void acquireWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) {
            return;
        }
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "overfield:server");
        wakeLock.setReferenceCounted(false);
        wakeLock.acquire();
    }

    private void releaseWakeLock() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
            }
        } catch (Throwable ignored) {
        }
        wakeLock = null;
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        NotificationChannel ch = new NotificationChannel(
                CHANNEL_ID, getString(R.string.notif_channel), NotificationManager.IMPORTANCE_LOW);
        ch.setDescription("开放空间手机服务端运行状态");
        ch.setShowBadge(false);
        nm.createNotificationChannel(ch);
    }

    private Notification buildNotification(String text) {
        Intent open = new Intent(this, MainActivity.class);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent content = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Intent stop = new Intent(this, ServerService.class).setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 1, stop,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        b.setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentTitle("开放空间 · 手机服务端")
                .setContentText(text)
                .setContentIntent(content)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .addAction(new Notification.Action.Builder(
                        android.R.drawable.stat_notify_sync, "停止服务", stopPi).build());
        return b.build();
    }

    private void updateNotification(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        nm.notify(NOTIF_ID, buildNotification(text));
    }

    private void copyAsset(String name, File dst) throws Exception {
        File tmp = new File(dst.getParentFile(), dst.getName() + ".tmp");
        try (InputStream in = getAssets().open(name);
             OutputStream out = new FileOutputStream(tmp)) {
            byte[] buf = new byte[1024 * 256];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
            }
        }
        if (dst.exists() && !dst.delete()) {
            throw new Exception("cannot replace " + dst);
        }
        if (!tmp.renameTo(dst)) {
            throw new Exception("cannot rename payload zip");
        }
    }

    private void writeStatus(String text) {
        try {
            File f = new File(getFilesDir(), "server_status.txt");
            try (FileOutputStream out = new FileOutputStream(f)) {
                out.write(text.getBytes(StandardCharsets.UTF_8));
            }
        } catch (Throwable ignored) {
        }
    }

    private void appendLog(String text) {
        try {
            File f = new File(getFilesDir(), "server.log");
            try (FileOutputStream out = new FileOutputStream(f, true)) {
                out.write(("\n" + text + "\n").getBytes(StandardCharsets.UTF_8));
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void onDestroy() {
        releaseWakeLock();
        serviceRunning = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
