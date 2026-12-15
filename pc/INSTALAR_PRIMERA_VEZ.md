# Instalar Cámaras Toapanta en Windows

## Elegir la descarga

- **Windows 7 SP1 de 64 bits, paquete portátil.** Extraiga el ZIP completo en una carpeta nueva y conserve la carpeta `runtime`. Incluye Python 3.8.10 y las bibliotecas. Pase directamente a la elección del visor.
- **Paquete estándar de [GitHub](https://github.com/eslay07/camaras-toapanta/releases/latest).** Descargue `Camaras_Toapanta_PC_v*.zip`. En Windows 7 SP1 de 64 bits instale [Python 3.8.10 de 64 bits](https://www.python.org/downloads/release/python-3810/) con Tcl/Tk, pip y la opción de agregar Python al PATH. En Windows 10/11 use Python 3.10, 3.11 o 3.12. Extraiga el ZIP y ejecute `INSTALAR_UNA_VEZ.bat` con conexión a Internet. Espere a ver **Instalación terminada**.

## Elegir el visor

- **PC principal.** Abra `CAMARAS_TOAPANTA.bat` y configure Arlo o la dirección RTSP real de la cámara genérica. Puede usar ambas. Para probar la interfaz sin usar la cuenta, abra `CAMARAS_TOAPANTA_DEMO.bat`.
- **Segunda PC en la misma red.** Abra `SEGUNDA_PC.bat`. Recibe únicamente las imágenes de las cámaras Arlo desde la principal. Es la opción recomendada si Windows 7 muestra 403.

## Vincular dos PC

1. Compruebe que la PC principal muestra video. Pulse **Otra PC** y después **Activar enlace**. Aparecerán la dirección local y una clave de ocho grupos.
2. En la segunda PC, introduzca ambos datos en **Vincular**. Mantenga marcada **Recordar la conexión en Windows** y pulse **Conectar**. La clave de ocho grupos es exclusiva de este vínculo. Los códigos de Arlo y Android tienen otras funciones.
3. Deje abierto el visor principal. Si se apaga esa PC, vuelva a abrirlo al encenderla. El segundo visor reintentará la conexión. Si cambió la dirección de la principal, actualícela en **Vincular**.
4. Para retirar el acceso pulse **Otra PC → Desactivar y revocar** en la principal. **Olvidar vínculo** borra los datos guardados en la secundaria.

Use una red privada de confianza y mantenga los relojes de las dos PC sincronizados. Si Windows solicita acceso de red, limite el permiso de la PC principal a la red privada. Evite publicar el puerto del visor en Internet. Quien tenga la clave y acceso a la red podrá ver el video mientras el vínculo siga activo.

## Si Arlo pide verificar la PC

Elija un método habilitado en su cuenta. Con correo o SMS ingrese el último código de seis dígitos en la ventana del visor. Puede pegarlo con espacios o guiones. Con la aprobación móvil, acepte la solicitud en Arlo Secure. El programa nunca necesita que envíe el código por chat.

**Guardar contraseñas en Windows** permite renovar la sesión si Arlo todavía reconoce la PC. Si pide una autorización nueva, pulse **Reconectar** una sola vez. Un 403 indica acceso denegado y un 429 indica un límite de solicitudes. La hora que se muestra es el final de la pausa local. Arlo decide si acepta el siguiente intento.

## Actualizar

En la edición estándar, abra el visor principal para buscar la actualización o instale el nuevo ZIP sobre la misma carpeta con el visor cerrado. Vuelva a ejecutar `INSTALAR_UNA_VEZ.bat`. Si solo usa la segunda PC, actualice su carpeta manualmente. Para la edición portátil extraiga el paquete portátil nuevo completo en otra carpeta. Mantenga el mismo usuario de Windows para recuperar las preferencias. Evite copiar la carpeta de sesión, las credenciales o el entorno privado a otra PC.
