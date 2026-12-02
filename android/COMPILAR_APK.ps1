# Compila y firma Cámaras Toapanta Android sin Gradle.
# Usa el Android SDK y JDK ya instalados en este equipo.
#
#   COMPILAR_APK.bat
#   (o) powershell -ExecutionPolicy Bypass -File COMPILAR_APK.ps1 -Keystore "C:\ruta\firma.jks" -Alias jimmy
#
# Para instalar encima de la versión 1.3.3 sin perder la sesión Arlo, use la
# MISMA firma (keystore) que la versión anterior.

param(
    [string]$Keystore = "",
    [string]$Alias = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Build = Join-Path $Root "build"

function Paso($texto) { Write-Host ""; Write-Host "==> $texto" -ForegroundColor Cyan }
function Falla($texto) { Write-Host ""; Write-Host "ERROR: $texto" -ForegroundColor Red; exit 1 }
function Ejecutar($exe, [string[]]$argumentos) {
    & $exe @argumentos
    if ($LASTEXITCODE -ne 0) { Falla "$([IO.Path]::GetFileName($exe)) terminó con código $LASTEXITCODE" }
}

# ---------- SDK
$candidatosSdk = @($env:ANDROID_HOME, $env:ANDROID_SDK_ROOT,
    "$env:LOCALAPPDATA\EcuabetMovilBuild\sdk", "$env:LOCALAPPDATA\Android\Sdk") |
    Where-Object { $_ -and (Test-Path (Join-Path $_ "build-tools")) }
if (-not $candidatosSdk) { Falla "No se encontró el Android SDK (build-tools)." }
$Sdk = @($candidatosSdk)[0]

$BuildTools = Get-ChildItem (Join-Path $Sdk "build-tools") -Directory |
    Where-Object { Test-Path (Join-Path $_.FullName "aapt2.exe") } |
    Sort-Object { [version]($_.Name -replace '[^0-9.].*$', '') } -Descending |
    Select-Object -First 1
if (-not $BuildTools) { Falla "No hay build-tools con aapt2.exe en $Sdk" }
$BT = $BuildTools.FullName

$Platform = Join-Path $Sdk "platforms\android-35\android.jar"
if (-not (Test-Path $Platform)) {
    $Platform = Get-ChildItem (Join-Path $Sdk "platforms") -Directory |
        Sort-Object { [int]($_.Name -replace '\D', '') } -Descending |
        ForEach-Object { Join-Path $_.FullName "android.jar" } |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Platform) { Falla "No hay ninguna plataforma (android.jar) en $Sdk\platforms" }

# ---------- JDK
$Javac = $null
foreach ($base in @($env:JAVA_HOME, "$env:LOCALAPPDATA\EcuabetMovilBuild\jdk")) {
    if ($base -and (Test-Path $base)) {
        $Javac = Get-ChildItem $base -Recurse -Filter javac.exe -ErrorAction SilentlyContinue |
            Select-Object -First 1 -ExpandProperty FullName
        if ($Javac) { break }
    }
}
if (-not $Javac) { $Javac = (Get-Command javac.exe -ErrorAction SilentlyContinue).Source }
if (-not $Javac) { Falla "No se encontró javac.exe (JDK)." }
$JdkBin = Split-Path -Parent $Javac
$env:JAVA_HOME = Split-Path -Parent $JdkBin
$env:PATH = "$JdkBin;$env:PATH"
$Jar = Join-Path $JdkBin "jar.exe"
$Keytool = Join-Path $JdkBin "keytool.exe"

$manifest = Get-Content (Join-Path $Root "AndroidManifest.xml") -Raw
$version = [regex]::Match($manifest, 'android:versionName="([^"]+)"').Groups[1].Value
Write-Host "Cámaras Toapanta Android $version"
Write-Host "SDK:         $Sdk"
Write-Host "Build-tools: $($BuildTools.Name)"
Write-Host "Plataforma:  $Platform"
Write-Host "JDK:         $env:JAVA_HOME"

# ---------- Compilación
if (Test-Path $Build) { Remove-Item $Build -Recurse -Force }
New-Item -ItemType Directory -Force -Path "$Build\classes", "$Build\dex" | Out-Null

Paso "Compilando recursos (aapt2)"
Ejecutar "$BT\aapt2.exe" @("compile", "--dir", (Join-Path $Root "res"), "-o", "$Build\res.zip")
Ejecutar "$BT\aapt2.exe" @("link", "-o", "$Build\base.apk", "-I", $Platform,
    "--manifest", (Join-Path $Root "AndroidManifest.xml"),
    "--min-sdk-version", "23", "--target-sdk-version", "35", "$Build\res.zip")

Paso "Compilando Java"
$fuentes = Get-ChildItem (Join-Path $Root "src") -Recurse -Filter *.java | ForEach-Object { $_.FullName }
$argfile = "$Build\fuentes.txt"
[IO.File]::WriteAllLines($argfile, ($fuentes | ForEach-Object { '"' + ($_ -replace '\\', '/') + '"' }))
Ejecutar $Javac @("-source", "8", "-target", "8", "-encoding", "UTF-8", "-Xlint:-options",
    "-classpath", $Platform, "-d", "$Build\classes", "@$argfile")
Ejecutar $Jar @("cf", "$Build\classes.jar", "-C", "$Build\classes", ".")

Paso "Convirtiendo a DEX (d8)"
Ejecutar "$BT\d8.bat" @("--release", "--min-api", "23", "--lib", $Platform,
    "--output", "$Build\dex", "$Build\classes.jar")

Paso "Empaquetando"
Copy-Item "$Build\base.apk" "$Build\unsigned.apk"
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::Open("$Build\unsigned.apk", "Update")
try {
    [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, "$Build\dex\classes.dex", "classes.dex") | Out-Null
} finally { $zip.Dispose() }
Ejecutar "$BT\zipalign.exe" @("-p", "-f", "4", "$Build\unsigned.apk", "$Build\aligned.apk")

# ---------- Firma
Paso "Firmando"
if (-not $Keystore) {
    Write-Host "Ruta de la firma usada en la versión 1.3.3 (.jks / .keystore)."
    Write-Host "Deje vacío para crear una firma NUEVA (habrá que desinstalar la app anterior)."
    $Keystore = Read-Host "Keystore"
}
if (-not $Keystore) {
    $Keystore = Join-Path $Root "firma\camaras_toapanta_nueva.jks"
    $Alias = "camaras"
    if (-not (Test-Path $Keystore)) {
        New-Item -ItemType Directory -Force -Path (Split-Path $Keystore) | Out-Null
        Write-Host "Creando firma nueva en $Keystore (guárdela: la necesitará en cada actualización)."
        Ejecutar $Keytool @("-genkeypair", "-keystore", $Keystore, "-alias", $Alias,
            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=Jimmy Toapanta, O=Camaras Toapanta, C=EC")
    }
}
if (-not (Test-Path $Keystore)) { Falla "No existe la firma: $Keystore" }
if (-not $Alias) {
    $Alias = Read-Host "Alias de la clave (Enter para usar el primero de la firma)"
}
$salida = Join-Path $Build "Camaras_Toapanta_Android_v$version.apk"
$firmar = @("sign", "--ks", $Keystore, "--out", $salida)
if ($Alias) { $firmar += @("--ks-key-alias", $Alias) }
$firmar += "$Build\aligned.apk"
Ejecutar "$BT\apksigner.bat" $firmar
Ejecutar "$BT\apksigner.bat" @("verify", "--print-certs", $salida)

Paso "Listo"
$hash = (Get-FileHash $salida -Algorithm SHA256).Hash
Write-Host "APK:     $salida"
Write-Host "Tamaño:  $((Get-Item $salida).Length) bytes"
Write-Host "SHA-256: $hash"
