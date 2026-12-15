# Cámaras Toapanta

Aplicación de seguridad hecha por **Jimmy Toapanta**.

El visor principal permite ver hasta dos Arlo y una cámara genérica RTSP.
Puede mostrar una, dos o tres cámaras, reproducir el audio de la principal
y mover la genérica cuando es compatible con ONVIF.

**Si Windows 7 recibe un 403 de Arlo**, use `SEGUNDA_PC.bat` para ver Arlo
desde la PC que ya tiene acceso. Consulte la [guía de instalación](INSTALAR_PRIMERA_VEZ.md)
y las [notas de versión](NOTAS_VERSION.md).

## Instalación

En el ZIP estándar instale Python con Tcl/Tk y pip. Extraiga el paquete,
ejecute `INSTALAR_UNA_VEZ.bat` y espere **Instalación terminada**.
Use `CAMARAS_TOAPANTA.bat` en la PC principal. Para probar sin una cuenta
ni cámaras, abra `CAMARAS_TOAPANTA_DEMO.bat`.

| Equipo | Python | Componentes |
|---|---|---|
| Windows 7 SP1 de 64 bits | 3.8.10 de 64 bits | `requirements-py38-win7.txt` |
| Windows 10/11 | 3.10, 3.11 o 3.12 | `requirements.txt` |

El instalador selecciona los componentes para el entorno privado `.venv`.
La edición portátil, si la tiene, incluye Python en `runtime` y se abre
directamente. Use un paquete portátil completo al actualizarla.

## Ver Arlo en dos PC

1. En la principal pulse **Otra PC → Activar enlace**. Deje el programa abierto.
2. En la otra PC de la misma red privada abra `SEGUNDA_PC.bat` e introduzca
   la dirección y la clave de ocho grupos. **Recordar la conexión en Windows**
   permite volver a abrir el visor después de apagar la PC.
3. Si se interrumpe la red, el visor secundario espera y vuelve a conectarse.
   Si cambió la IP de la principal, corríjala en **Vincular**.

El enlace local está desactivado de fábrica. La clave sirve solo para ver
las dos cámaras Arlo. Se envían imágenes recientes cifradas, sin audio, URL,
contraseñas ni sesiones de Arlo. Las dos PC deben tener la hora correcta.
**Detener todo** activa la privacidad para las vistas compartidas y afecta
también a las cámaras Arlo. Para retirar únicamente el acceso de la otra PC
use **Otra PC → Desactivar y revocar**. El código de Android es independiente.

Si necesita equipos independientes, Arlo permite
[compartir las cámaras con otra cuenta](https://kb.arlo.com/000039106/How-can-multiple-people-access-the-same-Arlo-account)
desde Arlo Secure sin una suscripción. El acceso directo en cada equipo
depende de que Arlo acepte la sesión de ese equipo.

## Optimización para PC antigua

El visor conserva el cuadro más reciente, limita la reproducción a seis
imágenes por segundo y reduce las imágenes grandes antes de presentarlas.
Solo mantiene abiertas las cámaras visibles o solicitadas por la otra PC.
Para la genérica elija el flujo de baja resolución que indique su fabricante.
El visor usa OpenCV para RTSP y FFmpeg para el video seguro RTSPS.

## Configuración de Arlo

Elija en **Configurar** un método disponible en la cuenta. Para correo o SMS,
escriba el código de seis dígitos del mensaje más reciente. Puede incluir
espacios o guiones. Si elige el celular, abra Arlo Secure y apruebe la solicitud.

Al abrir el programa se comprueba la sesión guardada. Si ha vencido y eligió
**Guardar contraseñas en Windows**, el visor intenta renovarla cuando la PC
sigue siendo de confianza. Si Arlo exige otra autorización, pulse
**Reconectar** una sola vez. Una desconexión de video por sí sola no inicia
otra verificación. El servidor puede retirar la confianza o caducar la sesión.

- **403** indica que el servicio denegó el acceso. **429** indica un límite
  de solicitudes. La pausa local se conserva tras cerrar o actualizar el
  programa. Su final no garantiza que Arlo acepte el acceso.
- **Cámara desconectada** indica que la base informa que esa cámara no está
  disponible. Compruebe la imagen en Arlo Secure. El visor seguirá intentando
  recuperar el video sin cerrar la sesión de las otras cámaras.

Las contraseñas y el vínculo recordado se guardan en el Administrador de
credenciales de Windows. Los archivos privados de sesión permanecen en
`%APPDATA%\CamarasToapanta\arlo`. No comparta esa carpeta.

## Configuración de la cámara genérica

En la aplicación original de la cámara busque una opción llamada:

- **RTSP**;
- **ONVIF**;
- **NVR / NAS**;
- **Transmisión local** o **Local streaming**.

Active esa opción y copie su dirección. Un ejemplo de formato es:

```text
rtsp://192.0.2.10:554/stream1
```

Escriba usuario y contraseña en sus campos separados. Si pega una dirección
que ya contiene ambos, el visor los separa automáticamente para no dejar la
contraseña en el archivo de configuración.

Si la cámara solo funciona por la nube de su fabricante y no ofrece RTSP,
ONVIF o una dirección HTTP de video, no puede añadirse todavía sin conocer su
marca, modelo y protocolo privado.

## Controles

- **Vista — 1 cámara**: abre la cámara principal en toda el área disponible.
- **Vista — 2 cámaras**: divide la pantalla entre la principal y la segunda.
- **Vista — 3 cámaras**: presenta las tres cámaras al mismo tiempo.
- **Principal / Segunda**: permite elegir qué cámara ocupa cada espacio.
- **Audio principal**: enciende un solo canal de audio para evitar eco y
  reducir el consumo de la PC.
- **Mover genérica**: mantenga presionadas las flechas para girar; suelte para
  detener. `⌂` regresa a la posición inicial y `■` detiene el movimiento.
- **Reconectar**: vuelve a solicitar los videos visibles.
- **Detener todo**: activa la privacidad, cierra todas las vistas y apaga las
  dos Arlo también para su aplicación oficial.
- **Reactivar cámaras**: enciende nuevamente las Arlo y permite las vistas de
  Windows, Android y VLC.
- **Configurar**: cambia cuenta, dirección o credenciales.
- `↗` en una cámara: muestra únicamente esa cámara, ocultando todos los demás
  controles y elementos de Windows.
- Doble clic sobre el video: abre esa cámara en pantalla completa.
- **Pantalla completa** o `F11` oculta los controles. Con dos o tres cámaras
  cada imagen entra en su panel sin recortes ni deformación. Puede quedar
  espacio oscuro en los bordes. Si amplía una de esas cámaras también se ve
  completa. En pantallas 4:3 y 16:10, las dos Arlo se ven una sobre la otra
  para aprovechar mejor el espacio. Con la genérica al lado se conservan
  las dos columnas.
- **Ajuste**, la tecla `A` o un clic derecho alternan entre **Llenar**
  (puede recortar), **Completa** (mantiene toda la imagen) y **Estirar**
  (cambia las proporciones). Al volver a pantalla completa desde una vista
  de dos o tres cámaras se recupera **Completa**. La ventana normal y la
  vista de una sola cámara conservan sus preferencias independientes.
- La **cámara genérica** muestra sus dos lentes separadas por una **línea
  roja**. En paneles muy anchos (fila inferior de la vista de tres cámaras)
  las lentes se colocan lado a lado.
- La **actualización automática** del visor principal estándar consulta GitHub y
  si hay una versión nueva la instala sola y se reabre (conserva `.venv`, la
  configuración y la sesión Arlo). **Buscar actualización** lo hace a mano.
  Para desactivarlo: `"buscar_actualizaciones": false` en
  `%APPDATA%\CamarasToapanta\config.json`.
- `Esc`: sale de pantalla completa.

El visor intenta reconectar automáticamente cada video cuando se interrumpe.

## Ver las cámaras con VLC

VLC debe estar conectado a la misma red Wi-Fi de la casa. Para las cámaras
Arlo, mantenga abierta **Cámaras Toapanta** en la PC porque el programa solicita
a Arlo una dirección temporal cada vez que VLC abre la lista.

En VLC use **Medio > Abrir ubicación de red** en Windows o
**Más > Nuevo flujo** en Android. Pegue uno de estos enlaces:

```text
Cámara genérica:
http://192.0.2.10:8765/vlc/generica.m3u?codigo=CODIGO

Arlo 1:
http://192.0.2.10:8765/vlc/arlo1.m3u?codigo=CODIGO

Arlo 2:
http://192.0.2.10:8765/vlc/arlo2.m3u?codigo=CODIGO
```

El audio incluido en cada transmisión se reproduce desde VLC. Si no se oye,
active el altavoz de VLC y revise **Audio > Pista de audio**. VLC permite ver
video y audio, pero no controla el movimiento PTZ de la cámara genérica; para
moverla use Cámaras Toapanta en la PC o en Android.

Si una Arlo no abre, cierre su vista en la aplicación oficial de Arlo, espere
unos segundos y vuelva a abrir el enlace en VLC. También puede pulsar
**Reconectar** en Cámaras Toapanta. El código del enlace es privado para la red
de la casa y no debe publicarse. `CODIGO` es el número de 8 cifras que muestra
la barra del visor (`ANDROID … · CÓDIGO …`); cada PC genera el suyo al
instalarse. Tras 8 intentos fallidos desde un mismo equipo, el acceso se
bloquea 5 minutos.

El enlace VLC protegido de la genérica respeta **Detener todo**. La dirección
RTSP directa de la cámara puede saltarse ese control; para apagarla también en
la aplicación del fabricante, el equipo debe ofrecer apagado remoto o estar
conectado a un enchufe inteligente.

## Diagnóstico de red

Encienda la cámara genérica y abra `DIAGNOSTICAR_RED.bat`. El diagnóstico:

- solo revisa la red local;
- no prueba contraseñas;
- no cambia configuraciones;
- marca dispositivos que exponen puertos comunes de cámaras.

## Dirección de la cámara

Las IP de ejemplo se deben reemplazar por las reales. Consulte la IP de la
cámara genérica en su aplicación o en el router. En **Otra PC** se muestra
la dirección del visor principal. Las cámaras Arlo conectadas a su base se
eligen por cuenta y nombre.

## Archivos de la aplicación

La configuración sin contraseñas y el registro se guardan en:

```text
%APPDATA%\CamarasToapanta
```

Si existía la versión anterior, su configuración y sus credenciales se migran
automáticamente sin borrar los datos originales.

La aplicación usa Python, OpenCV y FFmpeg para video, SoundDevice para audio,
Tkinter para la pantalla, PyAarlo para Arlo y ONVIF local para el movimiento.

Nombre: **Cámaras Toapanta**  
Autor: **Jimmy Toapanta**  
Versión **1.6.13**
