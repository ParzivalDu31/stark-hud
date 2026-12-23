# Stark HUD — contrôle gestuel de macOS façon J.A.R.V.I.S.

Pilote ton Mac avec la main devant la caméra (FaceTime ou iPhone en Caméra de continuité), avec une interface
holographique cyan : réacteur Arc animé, anneaux autour de la main, télémétrie système en direct, voix macOS.

Tout est dans un seul fichier : [`stark_hud_jarvis.py`](stark_hud_jarvis.py) (Python, OpenCV, MediaPipe, Quartz).

## Gestes

| Geste | Action |
|---|---|
| Index levé, les 3 autres doigts repliés | Déplace le curseur |
| Pincer pouce + index | Clic ; **maintenu** = glisser / redimensionner une fenêtre |
| Deux pincements rapides, ou pouce + majeur | Double-clic |
| Pouce + annulaire | Clic droit |
| Index + majeur levés et collés, main qui monte / descend | Défilement (vitesse proportionnelle) |
| Main grande ouverte 1 s | Mission Control |
| Poing fermé 1,2 s | Veille (plus aucune action) ; rouvrir la main reprend |
| Deux mains qui pincent (0,25 s), puis écarter / rapprocher | Zoom avant / arrière (Cmd + « + » / Cmd + « − ») |

Touches (dans la fenêtre du HUD) : `M` mini-HUD flottant 320×180 / plein HUD · `C` changer de caméra ·
`D` afficher les mesures de détection en direct · `Q` quitter.

## Installation

Prérequis : macOS, [Homebrew](https://brew.sh) et **Python 3.9 à 3.12** (MediaPipe ne supporte pas encore 3.13+) :

```bash
brew install python@3.11
git clone https://github.com/ParzivalDu31/stark-hud.git && cd stark-hud
./setup.sh        # crée .venv, installe les dépendances, télécharge le modèle MediaPipe (~8 Mo)
./run.sh
```

### Permissions macOS (Réglages Système → Confidentialité et sécurité)

L'app qui lance le script (Terminal, iTerm…) doit être autorisée dans :

- **Caméra** — sans elle, aucune image ;
- **Accessibilité** — sans elle, le curseur, les clics, le défilement et le zoom ne bougent pas.

## Caméras

- Avec un **écran externe** branché, la **caméra de continuité de l'iPhone** est choisie en priorité, sinon la
  caméra FaceTime. Sans écran externe, c'est l'inverse.
- Capot fermé (mode clamshell), la caméra intégrée est aveugle : le HUD l'ignore et attend l'iPhone.
- Le HUD détecte tout seul un iPhone branché/débranché et bascule. `C` force un changement manuel.
- L'iPhone doit être sur le même identifiant Apple, déverrouillé et à proximité (ou en USB, « Se fier à cet
  ordinateur »), avec « Caméra de continuité » activée dans Réglages → Général → AirPlay et Continuité.
- La caméra de l'iPhone peut être limitée à ~24 images/s (selon la luminosité) ; la FaceTime fait 30.

## Comment ça marche (et réglages)

- **Détection** : MediaPipe `HandLandmarker` (API Tasks), en mode 1 main ; une 2ᵉ instance (2 mains) vérifie
  de temps en temps s'il y a une 2ᵉ main, pour le zoom.
- **Pincement** : décidé sur la distance *dans l'image* pouce-doigt rapportée à la taille de la paume (stable),
  validée par la 3D (qui est trop bruitée pour décider seule). Démarrage sur 2 images (1 si le contact est
  net), relâchement par hystérésis relative à la distance du pincement.
- **Curseur** : filtre « 1-euro » (stable à l'arrêt, sans retard en mouvement) puis lissage à 120 Hz dans un fil
  séparé ; mouvement prolongé pendant un trou de suivi court ; aucun clic quand la main fouette l'air.
- **Zoom** : les raccourcis sont envoyés avec les touches de **ta disposition clavier** (AZERTY, QWERTY…).
- **Économie** : au repos (pas de main, ou veille), la détection ne traite qu'1 image sur 4 (1 sur 8 après 8 s).

Chaque clic est noté sur la sortie standard :
`[CLIC] left | 2D=0.17 3D=0.42 | pose=point | reach …`. Si les clics ratent ou partent trop facilement,
ajuste `PINCH2_ON` (seuil de pincement, 0,24 par défaut) en tête de `stark_hud_jarvis.py`.

## Sécurité

- **Coupe-circuit** : plus de 5 clics en 3 s → veille automatique.
- Le curseur reste à 5 px des bords, et le coin haut-gauche de l'écran déclenche l'arrêt d'urgence de PyAutoGUI.
- Tout bouton de souris enfoncé est relâché à la veille, à la fermeture, ou si la main disparaît > 0,4 s.

## Performances (mesurées sur un MacBook Air M2, 8 cœurs)

| | CPU (100 % = 1 cœur) |
|---|---|
| Au repos (aucune main) | ~30-35 % |
| En usage actif (une main) | ~55-60 % |

Retard interne (caméra → curseur) ≈ 40-60 ms, plus la latence propre à la caméra.

## Tests

```bash
./.venv/bin/python tests/test_logic.py
```

Simule des mains (avec bruit de profondeur réaliste) et remplace les envois souris/clavier par un
enregistreur : rien n'est envoyé à ton écran. Vérifie : reprise du curseur après perte de suivi, absence de faux
clics (60 s de pointage, main qui fouette l'air), tapotements, glisser, relâchement, veille au poing, coupe-circuit.

## Dépannage

- **Caméra figée / « flux perdu »** : `sudo killall VDCAssistant AppleCameraAssistant`, puis relance.
- **« Modèle introuvable »** : lance `./setup.sh`, ou définis `STARK_HUD_MODEL=/chemin/hand_landmarker.task`.
- **Rien ne bouge malgré la détection** : permission *Accessibilité* manquante pour ton terminal.
- **Pas de voix** : la voix française « Thomas » doit être installée (Réglages → Accessibilité → Contenu énoncé).

## Limites

Testé sur un seul Mac (MacBook Air M2, macOS 26) avec la caméra FaceTime et la caméra de continuité d'un iPhone.
Les seuils de gestes ont été réglés avec des mains simulées et les mesures d'un seul utilisateur : selon ta façon
de pincer, ils peuvent demander un ajustement (touche `D` pour voir les valeurs en direct).
