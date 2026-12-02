## Cámaras Toapanta PC 1.6.1

Válida para **Windows 7 SP1 (Python 3.8.10)** y **Windows 10/11 (Python 3.10–3.12)**.

### Novedades de 1.6.1
- **Actualización automática al abrir el visor**: si hay una versión nueva en
  GitHub, se descarga, se instala y el visor se reabre solo. Funciona en
  carpetas normales y en copias de Git (avance a la etiqueta publicada).
- Corrección de "Arlo Web no reconoce este dispositivo": el identificador de
  la PC ante Arlo se guarda también en `config.json` y se restaura si
  `session.pickle` se pierde. Las versiones 1.5.x lo borraban al renovar la
  sesión, por eso Arlo veía un equipo nuevo y pedía el código cada vez.

## Cambios incluidos desde 1.6.0

### Correcciones
- Arlo ya no pide el código de verificación al cerrar el visor, al pulsar
  Reconectar ni cuando se corta Internet. El código se pide una sola vez por PC.
- Los fallos de red de Arlo se reintentan solos, sin ventanas emergentes.
- Se recuperó `visor_camaras/video.py`, que faltaba en la copia local.
- `requirements-py38-win7.txt` vuelve a estar en la línea principal; el
  instalador de Windows 7 ya no falla por no encontrarlo.
- Configurar ya no reinicia la vista ni otros ajustes guardados.
- Si falta la salida de audio (PortAudio), el video sigue funcionando.

### Pantalla
- Pantalla completa sin franjas negras: modo **Llenar** por defecto, sin
  cabeceras ni bordes, con 1 px entre cámaras.
- Botón **Ajuste**, tecla `A` o clic derecho: Llenar / Completa / Estirar.
- La cámara genérica doble muestra una **línea roja** entre sus dos lentes.

### Seguridad
- El código del puente Android/VLC ya no es un valor fijo publicado: cada PC
  genera uno aleatorio de 8 cifras. Hay límite de intentos fallidos.

### Actualizaciones
- Botón **Buscar actualización** para consultar GitHub manualmente.
  La actualización conserva `.venv`, la configuración y la sesión Arlo.
