## Cámaras Toapanta PC 1.6.13

- Con dos o tres cámaras, **Pantalla completa** y `F11` muestran todos los bordes del video. También funciona si la versión anterior tenía guardado **Llenar** o **Estirar**.
- En monitores 4:3 y 16:10 las dos Arlo se colocan una sobre la otra. La cámara genérica de doble lente conserva ambas imágenes completas y la separación roja queda entre las lentes.
- El visor de la segunda PC también aprovecha la pantalla completa. Pulse `Esc` para volver a los controles.

## Cámaras Toapanta PC 1.6.12

- Windows 7 SP1 de 64 bits usa Python 3.8.10. Los controles de configuración y conexión caben en 800 × 600.
- Arlo valida primero la sesión guardada. Si ha vencido y Windows guardó la contraseña, intenta renovarla con la confianza de esta PC. Si Arlo exige una verificación nueva, pulse **Reconectar**.
- El visor admite el código de seis dígitos por correo o SMS y la aprobación en Arlo Secure según los métodos de la cuenta. Conserva ceros iniciales y acepta espacios o guiones.
- Las pausas locales por 403 y 429 se conservan al cerrar. El visor muestra la hora del siguiente intento. Un 403 puede persistir por decisión del servicio.
- El video seguro de Arlo usa FFmpeg y vuelve a solicitar la imagen si se interrumpe. La señal **En vivo** aparece solo después de recibir video.
- Para ver Arlo en dos PC, active **Otra PC** en la principal y abra `SEGUNDA_PC.bat` en la otra. El enlace local cifrado requiere la principal encendida y el visor abierto. La segunda PC recibe solo video y no inicia sesión en Arlo.
- La cámara genérica sigue usando su dirección RTSP local en el visor principal.

Consulte [Instalación y vínculo entre equipos](https://github.com/eslay07/camaras-toapanta/blob/pc-v1.6.12/pc/INSTALAR_PRIMERA_VEZ.md).

## Cámaras Toapanta PC 1.6.11

- El visor respeta la pausa de Arlo al reconectar y tras actualizar.
- Las respuestas 403 y 429 conservan la confianza guardada de la PC.
- Guardar ajustes de la cámara genérica reutiliza la sesión Arlo activa.

## Cámaras Toapanta PC 1.6.10

- El instalador recupera pip dentro del entorno privado cuando falta la copia
  incluida con Python. También reconoce Python 3.10–3.12 desde el PATH.
- El instalador carga el visor y Tcl/Tk antes de confirmar que terminó.
- La configuración inicial deja vacía la URL de la cámara genérica y avisa si
  se intenta guardar la dirección de ejemplo 192.0.2.10.

## Cámaras Toapanta PC 1.6.9

- La comprobación previa de Arlo ya no impide iniciar sesión salvo que Arlo
  responda de verdad con un bloqueo (403/429). En 1.6.8 un fallo de la propia
  comprobación en Windows 7 se tomaba como bloqueo.
- El error completo de Arlo se muestra dentro del panel de la cámara (antes se
  cortaba al final de la línea superior).

## Cámaras Toapanta PC 1.6.8

- Corrige el cierre del visor con "Microsoft Visual C++ Runtime Library" en
  Windows 7: la biblioteca curl_cffi falla de forma nativa en ese sistema.
  En Windows 7/8 ya no se usa; se conecta con el método alternativo, que es
  el que Arlo acepta en ese equipo.
- La comprobación previa de Arlo se ejecuta en un proceso aparte: aunque una
  biblioteca falle, el visor sigue abierto.

## Cámaras Toapanta PC 1.6.7

- **Un solo ingreso de verdad:** si la sesión de Arlo guardada sigue vigente,
  el visor entra con ella (consulta de validación) y no vuelve a iniciar
  sesión al abrirse. No pide código ni cuenta como intento ante Arlo. Es lo
  mismo que hace la app Android.
- Cuando sí hay que iniciar sesión, se envía un único intento: ante un rechazo
  403/429 ya no se repite tres veces.
- Si Arlo sigue limitando la PC, la espera crece (30 min, 2 h, 6 h) y se
  respeta también tras cerrar, abrir o actualizar el visor.

## Cámaras Toapanta PC 1.6.6

- Corrige "Arlo rechazó el código de verificación" con la conexión
  alternativa: PyAarlo repetía el inicio de sesión con otra curva de cifrado
  tras escribir el código, Arlo enviaba un código nuevo y el escrito dejaba de
  valer. Ahora se usa una sola curva (la que pasó la comprobación).
- La ventana del código muestra lo que se escribe, la hora del envío y avisa
  si Arlo envió un código nuevo.
- El error incluye la respuesta exacta de Arlo (sin correo ni tokens).
- Si el equipo no tiene biblioteca de sonido, el audio se desactiva sin
  reintentar.

## Cámaras Toapanta PC 1.6.5

- Antes de iniciar sesión, el visor comprueba con una consulta sin
  credenciales qué método de conexión deja pasar la protección web de Arlo
  (no cuenta como intento de inicio de sesión ni envía códigos) y solo inicia
  sesión con uno que pase.
- Si ningún método pasa, no intenta iniciar sesión (no alarga el bloqueo) y
  muestra el diagnóstico de cada método, también durante la pausa.

## Cámaras Toapanta PC 1.6.4

- Vuelve a conectar con Arlo exactamente como la versión 1.5.5 (el método que
  sí funcionaba en todos los equipos, incluido Windows 7).
- Un solo intento de inicio de sesión cada vez: ya no se prueban varios
  métodos seguidos, porque Arlo lo interpreta como un ataque y alarga el
  bloqueo.
- Si Arlo bloquea temporalmente la PC (403/429), el visor espera 30 minutos
  **aunque se cierre y se vuelva a abrir**, y el siguiente intento usa otro
  método. "Reconectar" avisa antes de insistir durante la pausa.
- Al abrir, primero busca actualizaciones y después inicia sesión en Arlo: una
  actualización ya no provoca dos inicios de sesión seguidos.

## Cámaras Toapanta PC 1.6.3

- Nuevo método de conexión con Arlo coherente con la app oficial de iPhone
  (agente y huella de conexión de iOS), probado primero.
- Diagnóstico visible: si Arlo no conecta, el mensaje indica el resultado de
  cada método (por ejemplo `iphone:403 · chrome:500/SSLError`) para saber si
  es un bloqueo de Arlo o un fallo de conexión del propio equipo.

## Cámaras Toapanta PC 1.6.2

### Corrección: "La protección web de Arlo rechazó temporalmente esta PC" (403)
- El visor se presentaba ante Arlo como "Chrome 133 en Linux" mientras su
  conexión tenía la huella de otro navegador (Chrome 124 en Windows 7). La
  protección web de Arlo (Cloudflare) lo trataba como un bot y respondía 403.
- Ahora usa la identidad de la app oficial de Arlo (la misma que la app
  Android, que sí conecta) y, si aun así hay bloqueo, prueba otros métodos
  seguros (Safari, conexión alternativa) y recuerda el que funcionó.
- Ante un bloqueo 403 o 429 ya no reintenta cada minuto (eso mantenía el
  bloqueo): espera 15 minutos o más.
- Los mensajes de error muestran el código de Arlo para diagnosticar.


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
