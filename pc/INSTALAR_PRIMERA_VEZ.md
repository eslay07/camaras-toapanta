# Instalación única (1.6.1) — después todo se actualiza solo

Las PC con 1.5.x no tienen actualizador, así que esta versión se instala **una
sola vez** a mano. Desde aquí, cada vez que se abra el visor buscará en GitHub
y se actualizará solo.

1. Cierre Cámaras Toapanta.
2. Descargue `Camaras_Toapanta_PC_v1.6.1.zip` de
   https://github.com/eslay07/camaras-toapanta/releases
3. Descomprímalo **encima** de la carpeta `pc` actual (sobrescribir todo).
   Su `.venv`, su configuración y su sesión Arlo se conservan.
   Si el visor corre desde una copia de Git, basta con `git pull`.
4. Abra `INSTALAR_UNA_VEZ.bat` y espere "Instalación terminada".
5. Abra `CAMARAS_TOAPANTA.bat`.

Arlo pedirá el código **una última vez** en esa PC (la 1.5.x había borrado
su identificador). Después ya no volverá a pedirlo.

Windows 7: requiere Python 3.8.10 de 64 bits (el mismo de siempre).
