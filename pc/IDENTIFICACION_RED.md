# Identificación de red — Cámaras Toapanta

Aplicación hecha por **Jimmy Toapanta**.

Ejemplo con equipos probados en julio de 2026. Todas las direcciones son ficticias. Use la dirección real de la PC principal que se muestra en **Otra PC** y la IP de su cámara genérica indicada en su aplicación o router.

## Resultado confirmado

La estación central Arlo es:

```text
IP:      192.0.2.10
Marca:   Netgear
Servicio: TCP 554, RTSP con cifrado
```

Esto coincide con la arquitectura Arlo: las dos cámaras se comunican con la
base en una red privada y por eso no figuran como dos clientes Wi-Fi separados.

El valor **H8** que muestra la cuenta es una revisión de hardware del modelo
Arlo Pro original. El identificador de modelo que normalmente devuelve la
cuenta para esa generación es `VMC4030`.

## Cámara genérica

La cámara genérica quedó identificada en:

```text
IP:       192.0.2.10
Servicio: RTSP en TCP 554
Servidor: "macro-video rtsp server"
ONVIF:    TCP 8899, fabricante "macro-video-soft"
Modelo lógico: IPCamera
Firmware: 2.4
PTZ:      horizontal/vertical, posición inicial y hasta 100 presets
Video principal: H.265, 2304 × 2592, aproximadamente 14 fps
Substream:       H.265, 640 × 720, aproximadamente 14 fps
Audio:    PCMA, 8 kHz, mono
URL usada por Cámaras Toapanta:
          rtsp://192.0.2.10:554/live/ch00_1
```

El servidor respondió a `OPTIONS` y `DESCRIBE` sin pedir usuario ni
contraseña. La ruta `/live/ch00_1` ofrece el substream de menor resolución y es
la elegida por Cámaras Toapanta para reducir fuertemente el consumo de CPU y
memoria. El perfil ONVIF `PROFILE_000` respondió correctamente a movimiento y
parada; Cámaras Toapanta 1.2 usa ese perfil para los controles PTZ.

“Macro-video” identifica el software RTSP interno, pero no permite atribuir con
certeza la marca comercial ni el modelo exterior. Una foto nítida de la
etiqueta inferior o posterior permitiría completar ese dato.

Como el video está abierto a cualquier equipo de la red doméstica, se recomienda
activar autenticación RTSP desde la aplicación original si ofrece esa opción y
mantener la red Wi-Fi protegida.

## Video Arlo

La estación base conecta las cámaras con el servicio de Arlo. La dirección
que solicita `SEGUNDA_PC.bat` corresponde al visor de la PC principal.
La cámara genérica utiliza su propia dirección RTSP.

Una sesión de Arlo válida permite consultar las cámaras de la cuenta. Una
cámara individual puede seguir sin video. Compruebe que el dispositivo
correspondiente esté disponible en Arlo Secure.
