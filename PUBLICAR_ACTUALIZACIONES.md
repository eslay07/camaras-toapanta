# Publicar actualizaciones desde GitHub

Las aplicaciones instaladas consultan **GitHub Releases** de
`eslay07/camaras-toapanta`. Cada cliente reconoce solo sus etiquetas:

| Cliente | Etiqueta | Archivo adjunto que se descarga |
|---|---|---|
| PC (Windows 7 y Windows 10/11) | `pc-vX.Y.Z` | `Camaras_Toapanta_PC_vX.Y.Z.zip` (lo crea GitHub Actions) |
| Android | `android-vX.Y.Z` | cualquier `.apk` firmado adjunto |

Las versiones marcadas como *pre-release* o *draft* se ignoran: sirven para
probar antes de enviarlas a todos los equipos.

> El repositorio debe ser público para que los equipos puedan consultar las
> releases sin iniciar sesión en GitHub.

## PC

1. Cambie la versión en `pc/visor_camaras/__init__.py` (por ejemplo `1.6.1`).
2. Escriba los cambios en `pc/NOTAS_VERSION.md` (se muestran al usuario).
3. Compruebe la compatibilidad con ambos Python:

   ```bat
   py -3.8 -m compileall pc
   py -3.12 -m compileall pc
   ```

4. Haga commit y push a `main`:

   ```bat
   git commit -am "pc: versión 1.6.2"
   git push origin main
   ```

5. El flujo `.github/workflows/publicar-pc.yml` compila con Python 3.8 y 3.12
   y, si la versión todavía no tiene release `pc-vX.Y.Z`, empaqueta la carpeta
   `pc` y crea la release automáticamente. No hace falta crear etiquetas a mano.
   Si la versión no cambió, no publica nada.

En cada PC, al abrir el visor (sin intervención), o con **Buscar
actualización**: el visor se cierra, copia los archivos nuevos sobre su carpeta (sin
tocar `.venv`), ejecuta `INSTALAR_UNA_VEZ.bat /silencioso` para instalar
componentes nuevos si los hay, y vuelve a abrirse.

Reglas para que Windows 7 siga funcionando:

- No usar sintaxis de Python 3.9+ en tiempo de ejecución (`str.removeprefix`,
  `dict | dict`, `match`, `list[int]` fuera de anotaciones…). Mantener
  `from __future__ import annotations` en cada módulo.
- Si se necesita un paquete nuevo, añadirlo en **los dos** archivos de
  requisitos y, en `requirements-py38-win7.txt`, con una versión que todavía
  publique ruedas para Python 3.8 de 64 bits.

## Android

1. Suba `android:versionCode` (entero, siempre mayor) y `android:versionName`
   en `android/AndroidManifest.xml`.
2. Compile y firme el APK **con la misma firma de siempre**; Android rechaza
   una actualización firmada con otra clave.
3. Cree la release `android-vX.Y.Z` y adjunte el APK:

   ```bat
   git tag android-v1.4.0
   git push origin android-v1.4.0
   gh release create android-v1.4.0 Camaras_Toapanta_Android_v1.4.0.apk --title "Cámaras Toapanta Android 1.4.0" --notes "Cambios…"
   ```

En el teléfono: botón **Actualizar** (o la revisión automática diaria) →
**Descargar**. Android pedirá confirmar la instalación; los ajustes y la sesión
Arlo se conservan porque el paquete y la firma son los mismos.

La clave de firma nunca debe subirse al repositorio (`*.jks`, `*.keystore`
ya están en `.gitignore`).
