package com.jimmytoapanta.camaras;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Busca versiones nuevas publicadas en GitHub Releases con etiquetas
 * {@code android-vX.Y.Z} y un APK adjunto. No instala nada por sí solo:
 * abre la descarga para que Android pida confirmación al usuario.
 */
final class UpdateChecker {
    interface Callback {
        void onResult(Release release, String error);
    }

    static final class Release {
        final String version;
        final String notes;
        final String apkUrl;
        final String pageUrl;

        Release(String version, String notes, String apkUrl, String pageUrl) {
            this.version = version;
            this.notes = notes;
            this.apkUrl = apkUrl;
            this.pageUrl = pageUrl;
        }
    }

    static final String REPOSITORY = "eslay07/camaras-toapanta";
    private static final String API =
            "https://api.github.com/repos/" + REPOSITORY + "/releases?per_page=30";
    private static final String TAG_PREFIX = "android-v";

    private final Handler main = new Handler(Looper.getMainLooper());

    void check(String currentVersion, Callback callback) {
        Thread worker = new Thread(() -> {
            Release best = null;
            String error = null;
            try {
                JSONArray releases = new JSONArray(download(API));
                for (int index = 0; index < releases.length(); index++) {
                    JSONObject release = releases.optJSONObject(index);
                    if (release == null
                            || release.optBoolean("draft")
                            || release.optBoolean("prerelease")) {
                        continue;
                    }
                    String tag = release.optString("tag_name", "");
                    if (!tag.startsWith(TAG_PREFIX)) {
                        continue;
                    }
                    String version = tag.substring(TAG_PREFIX.length());
                    if (best != null && compare(version, best.version) <= 0) {
                        continue;
                    }
                    String apk = "";
                    JSONArray assets = release.optJSONArray("assets");
                    if (assets != null) {
                        for (int item = 0; item < assets.length(); item++) {
                            JSONObject asset = assets.optJSONObject(item);
                            if (asset != null && asset.optString("name", "")
                                    .toLowerCase(Locale.US).endsWith(".apk")) {
                                apk = asset.optString("browser_download_url", "");
                                break;
                            }
                        }
                    }
                    if (apk.isEmpty()) {
                        continue;
                    }
                    best = new Release(
                            version,
                            release.optString("body", "").trim(),
                            apk,
                            release.optString("html_url", "")
                    );
                }
                if (best != null && compare(best.version, currentVersion) <= 0) {
                    best = null;
                }
            } catch (Exception exception) {
                best = null;
                error = "No se pudo consultar GitHub";
            }
            Release result = best;
            String finalError = error;
            main.post(() -> callback.onResult(result, finalError));
        }, "Buscar-Actualizacion");
        worker.setDaemon(true);
        worker.start();
    }

    static int compare(String left, String right) {
        int[] a = parse(left);
        int[] b = parse(right);
        for (int index = 0; index < Math.max(a.length, b.length); index++) {
            int x = index < a.length ? a[index] : 0;
            int y = index < b.length ? b[index] : 0;
            if (x != y) {
                return x < y ? -1 : 1;
            }
        }
        return 0;
    }

    private static int[] parse(String value) {
        Matcher matcher = Pattern.compile("\\d+").matcher(value == null ? "" : value);
        int[] numbers = new int[4];
        int count = 0;
        while (matcher.find() && count < numbers.length) {
            try {
                numbers[count++] = Integer.parseInt(matcher.group());
            } catch (NumberFormatException ignored) {
                numbers[count++] = 0;
            }
        }
        int[] result = new int[count];
        System.arraycopy(numbers, 0, result, 0, count);
        return result;
    }

    private static String download(String address) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(address).openConnection();
        try {
            connection.setConnectTimeout(10_000);
            connection.setReadTimeout(15_000);
            connection.setRequestProperty("Accept", "application/vnd.github+json");
            connection.setRequestProperty("User-Agent", "CamarasToapanta-Android");
            if (connection.getResponseCode() != 200) {
                throw new IllegalStateException("HTTP " + connection.getResponseCode());
            }
            try (InputStream input = connection.getInputStream();
                 ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[8192];
                int count;
                while ((count = input.read(buffer)) >= 0) {
                    output.write(buffer, 0, count);
                }
                return new String(output.toByteArray(), StandardCharsets.UTF_8);
            }
        } finally {
            connection.disconnect();
        }
    }
}
