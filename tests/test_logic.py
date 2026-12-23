import os, sys, random, time, math
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import stark_hud_jarvis as j, Quartz
EV = []
j._mouse = lambda evtype, x, y, button=0, state=1: EV.append(evtype)
j.sound = lambda n: None
j.scroll_px = lambda dy: None
random.seed(21)
DOWN, UP = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp
BASE = {0:(320,300),5:(290,230),6:(288,200),9:(320,225),10:(320,198),13:(350,230),14:(352,205),17:(378,245),18:(382,222),3:(268,262),2:(280,275),1:(295,288)}
EXT = {12:(320,150),11:(320,170),16:(352,150),15:(352,170),20:(384,170),19:(384,190)}
CURL = {12:(318,252),11:(318,242),16:(345,254),15:(346,244),20:(372,262),19:(374,252)}
def hand(kind="point", r2=0.5, dx=0.0, nxy=0.6, zs=8.0):
    pts = dict(BASE)
    if kind == "point":
        pts.update(CURL); pts.update({7:(286,170), 8:(285,140)}); pts[4] = (285 + r2 * 89 * 0.8, 140 + r2 * 89 * 0.6)
    elif kind == "pinch":
        pts.update(EXT); pts[8] = (262, 246); pts[7] = (268, 215); pts[4] = (262 + r2 * 89, 246)
    elif kind == "fist":
        pts.update(CURL); pts.update({8:(300,255), 7:(296,245), 4:(310,262)})
    lm = [(320.0, 300.0)] * 21
    for k, v in pts.items(): lm[k] = v
    lm = [(x + dx + random.gauss(0, nxy), y + random.gauss(0, nxy)) for x, y in lm]
    return lm, [(x, y, random.gauss(0, zs)) for x, y in lm]
def feed(c, h, t): lm, lw = h; return c.update(lm, j.analyse(lm, lw), t)
def mapped(dx): return min(max(((285 + dx) / j.W - 0.18) / 0.64, 0), 1) * (j.SCREEN_W - 1)
ok = lambda b: "OK  " if b else "ECHEC"
FPS = 24.0
fails = 0
def check(cond, text):
    global fails
    print(ok(cond), text); fails += (not cond)

c = j.Controller(); t = 100.0
for i in range(40): feed(c, hand("point"), t); t += 1 / FPS
for i in range(10): c.lost(t); t += 1 / FPS
feed(c, hand("point", dx=150), t); t += 1 / FPS; feed(c, hand("point", dx=150), t)
err = abs(c.target[0] - mapped(150))
check(err < 0.12 * j.SCREEN_W, "1) main perdue 0,4 s puis reapparue 150 px plus loin : ecart apres 2 images = %.0f px (avant ~538 px pendant ~3 s)" % err)

c = j.Controller(); t = 100.0
for i in range(40): feed(c, hand("point"), t); t += 1 / FPS
for i in range(20): feed(c, hand("point", dx=i * 6.0), t); t += 1 / FPS
x_before = c.target[0]
for i in range(3): c.lost(t); t += 1 / FPS
adv = c.target[0] - x_before
check(adv > 15, "2) trou de suivi de 3 images en plein mouvement : le curseur avance encore de %.0f px" % adv)
for i in range(30): c.lost(t); t += 1 / FPS
x_end = c.target[0]
for i in range(5): c.lost(t); t += 1 / FPS
check(abs(c.target[0] - x_end) < 1, "   ne derive pas quand la main a vraiment disparu (%.1f px)" % abs(c.target[0] - x_end))

c = j.Controller(); t = 100.0; labs = []
for i in range(40): feed(c, hand("point"), t); t += 1 / FPS
EV.clear()
for i in range(120):
    inf = feed(c, hand("point", r2=random.choice([0.1, 0.18, 0.5, 0.15, 0.6]), dx=(i % 12) * 40.0 - 200), t); t += 1 / FPS; labs.append(inf["label"])
check(EV.count(DOWN) == 0 and "CURSOR LOCK" not in labs, "3) main qui fouette l'air (5 s), pouce flou : clics=%d, gels=%d" % (EV.count(DOWN), labs.count("CURSOR LOCK")))

c = j.Controller(); t = 100.0; n_ok = 0
for i in range(20): feed(c, hand("point"), t); t += 1 / FPS
for k in range(20):
    EV.clear()
    for r in (0.8, 0.7, 0.4, 0.15, 0.12, 0.4, 0.7, 0.8, 0.8, 0.8): feed(c, hand("pinch", r2=r), t); t += 1 / FPS
    n_ok += (EV.count(DOWN) == 1 and EV.count(UP) == 1)
    t += 1.5
check(n_ok >= 18, "4a) vrais tapotements : %d/20" % n_ok)

c = j.Controller(); t = 100.0
for i in range(15): feed(c, hand("point"), t); t += 1 / FPS
EV.clear(); r = 0.6
for i in range(1440):
    r = min(max(r + random.gauss(0, 0.04), 0.32), 0.9); feed(c, hand("point", r2=r, nxy=1.0, zs=12.0), t); t += 1 / FPS
check(EV.count(DOWN) == 0, "4b) 60 s de pointage, pouce qui flotte : %d clic(s) parasite(s)" % EV.count(DOWN))

c = j.Controller(); t = 100.0
for i in range(15): feed(c, hand("point"), t); t += 1 / FPS
EV.clear()
for r in [0.8, 0.5, 0.15] + [0.13] * 20: feed(c, hand("pinch", r2=r), t); t += 1 / FPS
held = c.down
for r in [0.2, 0.3, 0.4, 0.5, 0.6, 0.7]: feed(c, hand("pinch", r2=r), t); t += 1 / FPS
check(held and not c.down and EV.count(UP) == 1, "4c) pincement tenu puis ouvert : tenu=%s, relache ensuite=%s" % (held, not c.down))

c = j.Controller(); t = 100.0
for i in range(15): feed(c, hand("point"), t); t += 1 / FPS
for i in range(40): feed(c, hand("fist", nxy=0.3), t); t += 1 / FPS
check(c.standby, "4d) poing 1,7 s -> veille : %s" % c.standby)

c = j.Controller(); t = 100.0
for i in range(15): feed(c, hand("point"), t); t += 1 / FPS
for k in range(8):
    for r in (0.8, 0.3, 0.12, 0.12, 0.5, 0.8): feed(c, hand("pinch", r2=r), t); t += 1 / FPS
check(c.standby, "4e) rafale de 8 clics : coupe-circuit=%s" % c.standby)

c = j.Controller(); c.start(); time.sleep(0.2)
c0 = time.process_time(); time.sleep(2.0); idle_cpu = time.process_time() - c0
EV.clear(); c.cursor = [300.0, 300.0]; c.target = [300.0, 300.0]; c.set_target(900.0, 500.0); time.sleep(0.4); c.stop()
moves = sum(1 for e in EV if e == Quartz.kCGEventMouseMoved)
check(idle_cpu < 0.05 and moves > 20, "5) fil curseur : CPU au repos sur 2 s = %.0f ms | reprise : %d micro-deplacements en 0,4 s" % (idle_cpu * 1000, moves))
print("RESULTAT : %s" % ("TOUS LES TESTS PASSENT" if fails == 0 else "%d ECHEC(S)" % fails))
