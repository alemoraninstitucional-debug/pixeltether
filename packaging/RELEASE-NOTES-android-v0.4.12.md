**PixelTether Room 0.4.12 for Android: pre-release, AI-generated, built and tested on PC only. / PixelTether Room 0.4.12 para Android: pre-release, generada con IA, compilada y probada solo en PC.**

## English

- **3 and 4 players: everyone keeps their place after a pause.** Field (2 consoles + phone): after "Pause and wait
  for players", the consoles came back in another order and the room gave them swapped cable ends, so every game
  believed it was another player and the link was lost. The room now remembers which console sat where and gives
  each its old place back. Tip for 3-4 players: everyone joins with R2 before the phone presses Start, ideally
  before entering the game's multiplayer menu.
- **The phone is Player 1.** The consoles take Player 2, 3 and 4 in the order they join; without the phone
  playing, the consoles go in the order they join. Join with R2 before entering the game's multiplayer menu.
- **Smoother play.**
  - **New: game traffic over UDP with repetition.** Each frame's inputs and link data now also travel over UDP,
    and every packet repeats the last frames, so a lost Wi-Fi packet no longer freezes the game: the next packet
    already carries what was missing (before, TCP stopped everything until the resend, 200 ms or more). If nothing
    new is sent for 20 ms, the last packet is repeated. TCP still carries everything as a backup, and older
    consoles or phones keep working over TCP only. Tested on PC with 40% of the packets lost in both directions,
    2 and 4 players: the game kept going in sync.
  - Adaptive shared delay: the room now picks the delay from the measured network (it was fixed at 2 frames even
    when the Wi-Fi needed more, and the consoles waited on up to 75% of the frames). On a noisy Wi-Fi it can go
    up to 4 frames: a little more input lag, far fewer freezes. The room log notes each change.
  - Game packets are marked as voice/game traffic for the Wi-Fi (faster queue) and a lost packet is resent after
    one timeout instead of waiting longer and longer (each loss was a visible freeze).
- Trusts and bundles gpSP 2.3.8; keeps playing with consoles on gpSP 2.3.7 down to 2.0.0.

## Español

- **3 y 4 jugadores: cada uno conserva su lugar después de una pausa.** En pruebas reales (2 consolas + celular),
  después de "Pausar y esperar jugadores" las consolas volvían en otro orden y la sala les daba los extremos del
  cable intercambiados: cada juego creía ser otro jugador y se perdía el enlace. Ahora la sala recuerda qué consola
  iba en cada lugar y le devuelve el suyo. Consejo para 3-4 jugadores: que todos entren con R2 antes de que el
  celular pulse Iniciar, mejor antes de entrar al menú multijugador del juego.
- **El celular es el Jugador 1.** Las consolas son Jugador 2, 3 y 4 en el orden en que entran; si el celular no
  juega, las consolas van en el orden en que entran. Entra con R2 antes del menú multijugador del juego.
- **Juego más fluido.**
  - **Nuevo: el tráfico del juego por UDP con repetición.** Las entradas y los datos del cable de cada frame ahora
    también viajan por UDP, y cada paquete repite los últimos frames: un paquete perdido en el Wi-Fi ya no congela
    el juego, porque el siguiente ya trae lo que faltaba (antes TCP detenía todo hasta reenviarlo, 200 ms o más).
    Si no hay nada nuevo durante 20 ms, se repite el último paquete. TCP sigue llevando todo como respaldo, y las
    consolas o celulares con versiones anteriores siguen funcionando solo por TCP. Probado en PC con el 40% de los
    paquetes perdidos en ambas direcciones, 2 y 4 jugadores: el juego siguió sincronizado.
  - Retraso compartido adaptativo: la sala ahora elige el retraso según la red medida (estaba fijo en 2 frames
    aunque el Wi-Fi necesitara más, y las consolas esperaban en hasta el 75% de los frames). Con un Wi-Fi ruidoso
    puede subir hasta 4 frames: un poco más de retraso en los controles, muchos menos congelones. El registro de
    la sala anota cada cambio.
  - Los paquetes del juego van marcados como tráfico de voz/juego para el Wi-Fi (cola más rápida) y un paquete
    perdido se reenvía tras una sola espera, en vez de esperar cada vez más (cada pérdida era un congelón visible).
- Confía en gpSP 2.3.8 y lo incluye; sigue jugando con consolas con gpSP 2.3.7 hasta 2.0.0.
