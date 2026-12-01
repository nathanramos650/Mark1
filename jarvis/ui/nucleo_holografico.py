#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NÚCLEO HOLOGRÁFICO VIVO – esfera tecnológica 3D animada (pygame + numpy).

Integrado ao Jarvis: a janela do núcleo acompanha o estado do agente:
    set_state("processing")  -> quando começa a pensar
    set_state("responding")  -> quando começa a responder
    feed(0.0 .. 1.0)         -> pulsações sincronizadas (tokens/áudio)
    set_state("idle")        -> quando termina
"""
from __future__ import annotations

import io
import logging
import math
import os
import threading
import time
from enum import Enum

import numpy as np
import pygame

# ----------------------------------------------------------------------------
# CONFIGURAÇÃO
# ----------------------------------------------------------------------------
W = H = 900
CX, CY = W // 2, H // 2
FPS = 60
CAM = 5.0
SCALE = 205.0
UI_SCALE = 1.0

N_SHELL = 1900
N_INNER = 800
N_DUST = 500
N_ARCS = 150
N_RAYS = 48
N_CIRCUITS = 46
N_POLYS = 20
WAVE_LIFE = 1.4

BG = (2, 1, 0)
PAL = np.array([
    (255, 190, 40),
    (255, 205, 70),
    (255, 140, 0),
    (255, 100, 10),
    (255, 238, 110),
], dtype=np.float64) / 255.0
PAL_P = [0.30, 0.20, 0.22, 0.18, 0.10]


class State(Enum):
    IDLE = "REPOUSO"
    PROCESSING = "PROCESSANDO"
    RESPONDING = "RESPONDENDO"


PARAMS = {
    State.IDLE:       dict(speed=1.0, glow=1.0,  pulse_hz=0.30, depth=0.18, sparks=0.6, flow=0.8, wave_every=3),
    State.PROCESSING: dict(speed=3.6, glow=1.55, pulse_hz=2.20, depth=0.30, sparks=2.4, flow=3.2, wave_every=1),
    State.RESPONDING: dict(speed=1.8, glow=1.30, pulse_hz=0.90, depth=0.20, sparks=1.3, flow=1.7, wave_every=None),
}

# ----------------------------------------------------------------------------
# MATEMÁTICA 3D
# ----------------------------------------------------------------------------

def rx(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def ry(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def project(pts, R):
    q = pts @ R.T
    z = q[..., 2]
    p = CAM / (CAM + z)
    return CX + q[..., 0] * p * SCALE, CY - q[..., 1] * p * SCALE, z


def fade(z):
    return np.clip(0.62 - 0.38 * z, 0.12, 1.0)


def rand_unit(rng, n):
    d = rng.normal(size=(n, 3))
    norm = np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-12)
    return d / norm


def fib_sphere(n):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    th = math.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.sin(phi) * np.cos(th), np.cos(phi), np.sin(phi) * np.sin(th)], 1)


def draw_lines(surf, x0, y0, x1, y1, cols, width=1):
    line = pygame.draw.line
    for ax, ay, bx, by, c in zip(x0.tolist(), y0.tolist(), x1.tolist(), y1.tolist(), cols.tolist()):
        if c[0] | c[1] | c[2]:
            line(surf, c, (ax, ay), (bx, by), width)


def glow_sprite(size, color, power):
    lin = np.linspace(-1, 1, size)
    xx, yy = np.meshgrid(lin, lin)
    r = np.clip(1 - np.sqrt(xx ** 2 + yy ** 2), 0, 1)
    arr = ((r ** power)[..., None] * np.array(color, dtype=float)[None, None, :]).astype(np.uint8)
    return pygame.surfarray.make_surface(arr).convert()


# ----------------------------------------------------------------------------
# PARTÍCULAS
# ----------------------------------------------------------------------------
class ParticleSet:
    def __init__(self, rng, pts, bright_range, big_prob):
        n = len(pts)
        self.base = pts
        self.rad = np.linalg.norm(pts, axis=1)
        self.ang = np.arctan2(pts[:, 2], pts[:, 0])
        self.y = pts[:, 1]
        self.col = PAL[rng.choice(len(PAL), size=n, p=PAL_P)]
        self.bright = rng.uniform(*bright_range, n)
        self.tw_p = rng.uniform(0, 2 * math.pi, n)
        self.tw_f = rng.uniform(0.8, 3.2, n)
        self.dr_p = rng.uniform(0, 2 * math.pi, (n, 3))
        self.dr_f = rng.uniform(0.2, 0.9, (n, 3))
        self.big = rng.random(n) < big_prob

    def render(self, buf, R, t, flow_phase, glow, waves, drift=0.013):
        pos = self.base + drift * np.sin(t * self.dr_f + self.dr_p)
        sx, sy, z = project(pos, R)
        b = self.bright * (0.7 + 0.3 * np.sin(t * self.tw_f + self.tw_p))
        flow = (0.5 + 0.5 * np.sin(2.0 * self.ang + 3.0 * self.y - flow_phase)) ** 2
        b = b * (0.55 + 0.8 * flow)
        for r_w, s_w in waves:
            b = b + s_w * np.exp(-((self.rad - r_w) / 0.10) ** 2)
        b = b * fade(z) * glow
        c = np.clip(self.col * (b[:, None] * 255.0), 0, 255).astype(np.uint16)
        ix, iy = sx.astype(np.int64), sy.astype(np.int64)
        self._splat(buf, ix, iy, c)
        big = self.big
        if big.any():
            cb, xb, yb = c[big] // 2, ix[big], iy[big]
            self._splat(buf, xb + 1, yb, cb)
            self._splat(buf, xb, yb + 1, cb)
            self._splat(buf, xb + 1, yb + 1, cb)

    @staticmethod
    def _splat(buf, ix, iy, c):
        m = (ix >= 0) & (ix < buf.shape[0]) & (iy >= 0) & (iy < buf.shape[1])
        np.add.at(buf, (ix[m], iy[m]), c[m])


# ----------------------------------------------------------------------------
# LINHAS DE ENERGIA
# ----------------------------------------------------------------------------
class ArcSet:
    def __init__(self, rng, pts, gain=1.0, freq=(0.8, 2.4), floor=0.0):
        self.pts = pts
        self.L, self.K = pts.shape[:2]
        self.col = PAL[rng.choice(len(PAL), size=self.L, p=PAL_P)]
        self.freq = rng.uniform(*freq, self.L)
        self.off = rng.uniform(0, 2 * math.pi, self.L)
        self.spk = rng.uniform(0.5, 1.4, self.L)
        self.ph2 = rng.uniform(0, 1, self.L)
        self.gain, self.floor = gain, floor

    def level(self, ph):
        return self.floor + (1 - self.floor) * (0.5 + 0.5 * np.sin(ph * self.freq + self.off)) ** 2.5


def make_surface_arcs(rng, n, K=5):
    a = rand_unit(rng, n)
    perp = np.cross(a, rand_unit(rng, n))
    perp /= np.linalg.norm(perp, axis=1, keepdims=True)
    om = rng.uniform(0.25, 0.85, n)[:, None]
    b = a * np.cos(om) + perp * np.sin(om)
    u = np.linspace(0, 1, K)[None, :]
    s = np.sin(om)
    w1, w2 = np.sin((1 - u) * om) / s, np.sin(u * om) / s
    dirs = w1[..., None] * a[:, None, :] + w2[..., None] * b[:, None, :]
    r = 0.97 + 0.10 * np.sin(math.pi * u)
    return dirs * r[..., None]


def make_rays(rng, n, K=6):
    d = rand_unit(rng, n)
    u = np.linspace(0.05, 1, K) * 0.97
    return d[:, None, :] * u[None, :, None]


# ----------------------------------------------------------------------------
# ANÉIS
# ----------------------------------------------------------------------------
class Ring:
    def __init__(self, r, tx, tz, spin, style, prec=0.0, bright=0.9, width=1, col=0, nseg=96):
        self.r, self.tx, self.tz, self.spin, self.prec = r, tx, tz, spin, prec
        self.style, self.bright, self.width = style, bright, width
        self.col = PAL[col]
        self.nseg = nseg
        self.th0 = np.linspace(0, 2 * math.pi, nseg + 1)
        i = np.arange(nseg)
        if style == "dash":
            self.mask = (i % 5) < 3
        elif style == "arcs":
            self.mask = ((i / nseg) * 4 % 1.0) < 0.72
        else:
            self.mask = np.ones(nseg, dtype=bool)
        self.ticks = style == "ticks"


# ----------------------------------------------------------------------------
# O NÚCLEO
# ----------------------------------------------------------------------------
class TechOrb:
    def __init__(self):
        self.rng = np.random.default_rng(7)
        rng = self.rng
        self.state = State.IDLE
        self.cur = {k: v for k, v in PARAMS[State.IDLE].items() if k != "wave_every"}
        self.t = self.phase = self.flow_phase = self.spark_phase = self.pulse_phase = 0.0
        self.level = 0.6
        self.env = 0.0
        self._amp_in = 0.0
        self.waves = []
        self.wave_clock = 0.0
        self.last_wave = -9.0
        self.yaw = 0.0
        self.pitch = 0.0

        shell = fib_sphere(N_SHELL) * (0.93 + 0.07 * rng.random((N_SHELL, 1)))
        inner = rand_unit(rng, N_INNER) * (rng.random((N_INNER, 1)) ** (1 / 3) * 0.85)
        dust = rand_unit(rng, N_DUST) * (1.10 + 0.42 * rng.random((N_DUST, 1)))
        self.main = ParticleSet(rng, np.vstack([shell, inner]), (0.35, 1.0), 0.07)
        self.dust = ParticleSet(rng, dust, (0.25, 0.65), 0.04)

        self.arcs = ArcSet(rng, make_surface_arcs(rng, N_ARCS), gain=0.95)
        self.rays = ArcSet(rng, make_rays(rng, N_RAYS), gain=0.55, freq=(0.5, 1.6))

        self._build_rings()
        self._build_orbits()
        self._build_circuits()
        self._build_polys()

        self.buf = np.zeros((W, H, 3), dtype=np.uint16)
        self.layer = pygame.Surface((W, H)).convert()
        self.spr_halo = glow_sprite(512, (255, 150, 30), 2.2)
        self.spr_mid = glow_sprite(256, (255, 205, 80), 3.0)
        self.spr_hot = glow_sprite(128, (255, 250, 210), 4.0)
        self.font = pygame.font.Font(None, 22)
        self.font_big = pygame.font.Font(None, 30)

    # ---------------------------------------------------------------- build
    def _build_rings(self):
        tx, tz = 1.05, 0.25
        self.rings = [
            Ring(0.18, tx, tz, +0.90, "solid", 0.10, 1.0),
            Ring(0.28, tx, tz, -0.70, "dash", 0.10, 0.9, col=4),
            Ring(0.40, tx, tz, +0.50, "ticks", 0.10, 0.9),
            Ring(0.55, tx, tz, -0.45, "arcs", 0.10, 1.0, width=2, col=2),
            Ring(0.72, tx, tz, +0.35, "dash", 0.10, 0.9, col=1),
            Ring(0.90, tx, tz, -0.30, "ticks", 0.10, 1.0, width=2),
            Ring(1.12, tx, tz, +0.22, "arcs", 0.10, 1.0, col=3),
            Ring(1.32, tx, tz, -0.15, "dash", 0.10, 0.9, col=2),
            Ring(1.45, tx, tz, +0.10, "ticks", 0.10, 0.8, col=1),
            Ring(1.05, 0.20, 1.20, +0.28, "arcs", -0.08, 1.0, width=2, col=0),
            Ring(1.20, 1.00, -0.50, -0.20, "solid", +0.06, 0.55, col=2),
            Ring(1.38, -0.60, 0.70, +0.16, "dash", -0.05, 0.8, col=4),
        ]

    def _build_orbits(self):
        rng = self.rng
        self.orbits = []
        for a in np.linspace(0.38, 1.28, 8):
            e = rng.uniform(0.0, 0.35)
            w = rng.uniform(0.6, 1.5) / math.sqrt(a) * rng.choice([-1, 1])
            self.orbits.append(dict(
                a=a, b=a * math.sqrt(1 - e * e), w=w, phi0=rng.uniform(0, 2 * math.pi),
                prec=rng.uniform(-0.12, 0.12),
                R0=rx(rng.uniform(0, math.pi)) @ rz(rng.uniform(0, math.pi)),
                col=PAL[rng.choice(len(PAL), p=PAL_P)]))

    def _build_circuits(self):
        rng = self.rng
        pts, segs, nodes = [], [], []
        step = 0.07
        dx, dy = [step, 0, -step, 0], [0, step, 0, -step]
        for _ in range(N_CIRCUITS):
            lat = math.asin(rng.uniform(-0.93, 0.93))
            lon = rng.uniform(0, 2 * math.pi)
            R = rng.uniform(1.22, 1.45)
            d = int(rng.integers(0, 4))
            coords = [(lon, lat, 1.0), (lon, lat, R)]
            for _ in range(int(rng.integers(5, 10))):
                if rng.random() < 0.45:
                    d = (d + int(rng.choice([1, 3]))) % 4
                for _ in range(int(rng.integers(1, 3))):
                    lon += dx[d] / max(math.cos(lat), 0.35)
                    lat = max(-1.4, min(1.4, lat + dy[d]))
                    coords.append((lon, lat, R))
            base = len(pts)
            for lo, la, rr in coords:
                pts.append((rr * math.cos(la) * math.cos(lo), rr * math.sin(la), rr * math.cos(la) * math.sin(lo)))
            for k in range(len(coords) - 1):
                segs.append((base + k, base + k + 1))
            nodes.append(base + len(coords) - 1)
            nodes.append(base + 1)
        self.c_pts = np.array(pts)
        self.c_segs = np.array(segs)
        self.c_nodes = np.array(nodes)
        self.c_node_ph = rng.uniform(0, 2 * math.pi, len(nodes))

    def _build_polys(self):
        rng = self.rng
        m = N_POLYS
        c = rand_unit(rng, m)
        u = np.cross(c, rand_unit(rng, m))
        u /= np.linalg.norm(u, axis=1, keepdims=True)
        v = np.cross(c, u)
        self.poly = dict(
            c=c * rng.uniform(1.35, 1.55, (m, 1)), u=u, v=v, rad=rng.uniform(0.05, 0.12, m),
            spin=rng.uniform(0.3, 0.9, m) * rng.choice([-1, 1], m), tri=rng.random(m) < 0.5,
            off=rng.uniform(0, 6.28, m), n=6)

    # ---------------------------------------------------------------- estado
    def set_state(self, state):
        if isinstance(state, str):
            state = {
                "idle": State.IDLE, "repouso": State.IDLE,
                "processing": State.PROCESSING, "processando": State.PROCESSING,
                "responding": State.RESPONDING, "respondendo": State.RESPONDING,
            }.get(state.lower(), State.IDLE)
        if state != self.state:
            self.state = state
            self.wave_clock = 0.0
            if state != State.IDLE:
                self.spawn_wave(0.9)

    def feed(self, amplitude):
        a = max(0.0, min(1.0, float(amplitude)))
        self._amp_in = max(self._amp_in, a)
        if self.state == State.RESPONDING and a > 0.7 and self.t - self.last_wave > 0.25:
            self.spawn_wave(a)

    def spawn_wave(self, strength):
        self.waves.append([0.0, strength])
        self.last_wave = self.t

    def rotate(self, dx, dy):
        self.yaw += dx * 0.006
        self.pitch = max(-1.2, min(1.2, self.pitch + dy * 0.006))

    # ---------------------------------------------------------------- update
    def update(self, dt):
        self.t += dt
        tgt = PARAMS[self.state]
        k = 1 - math.exp(-dt * 2.2)
        for key in self.cur:
            self.cur[key] += (tgt[key] - self.cur[key]) * k
        self.phase += dt * self.cur["speed"]
        self.flow_phase += dt * self.cur["flow"]
        self.spark_phase += dt * self.cur["sparks"] * 0.3
        self.pulse_phase += dt * 2 * math.pi * self.cur["pulse_hz"]

        self._amp_in *= math.exp(-dt * 7)
        if self._amp_in > self.env:
            self.env += (self._amp_in - self.env) * (1 - math.exp(-dt * 35))
        else:
            self.env *= math.exp(-dt * 4.5)

        target = 0.6 * self.cur["glow"] + self.cur["depth"] * math.sin(self.pulse_phase)
        if self.state == State.RESPONDING:
            target += 0.75 * self.env
        rate = 14 if self.state == State.RESPONDING else 6
        self.level += (target - self.level) * (1 - math.exp(-dt * rate))

        we = tgt["wave_every"]
        if we:
            self.wave_clock += dt * self.cur["pulse_hz"]
            if self.wave_clock >= we:
                self.wave_clock = 0.0
                self.spawn_wave(0.35 if self.state == State.IDLE else 0.75)
        for w in self.waves:
            w[0] += dt
        self.waves = [w for w in self.waves if w[0] < WAVE_LIFE]

    # ---------------------------------------------------------------- draw
    def draw(self, screen):
        t, ph, g = self.t, self.phase, self.cur["glow"]
        layer = self.layer
        Rv = rx(0.38 + self.pitch) @ ry(self.yaw)
        R_main = Rv @ ry(0.10 * ph)
        R_dust = Rv @ ry(-0.06 * ph) @ rz(0.25)
        R_out = Rv @ ry(-0.09 * ph) @ rx(0.15)
        waves = [(0.1 + w[0] * 1.4, w[1] * (1 - w[0] / WAVE_LIFE) ** 1.5) for w in self.waves]

        buf = self.buf
        buf.fill(0)
        self.dust.render(buf, R_dust, t, self.flow_phase, g * 0.9, waves)
        self.main.render(buf, R_main, t, self.flow_phase, g, waves)
        np.minimum(buf, 255, out=buf)
        arr = pygame.surfarray.pixels3d(layer)
        arr[:] = buf.astype(np.uint8)
        del arr

        for rg in self.rings:
            self._draw_ring(layer, rg, Rv, ph, t, g)
        self._draw_arcs(layer, self.arcs, R_main, ph, g)
        self._draw_arcs(layer, self.rays, R_main, ph, g)
        self._draw_orbits(layer, Rv, ph, g)
        self._draw_circuits(layer, R_out, t, ph, g)
        self._draw_polys(layer, R_out, ph, g)
        for r_w, s_w in waves:
            rad = int(r_w * SCALE)
            c = tuple(int(v * min(1.0, s_w)) for v in (255, 175, 45))
            if rad > 2 and max(c) > 4:
                pygame.draw.circle(layer, c, (CX, CY), rad, 2)

        screen.fill(BG)
        screen.blit(layer, (0, 0), special_flags=pygame.BLEND_ADD)
        small = pygame.transform.smoothscale(layer, (W // 4, H // 4))
        b1 = pygame.transform.smoothscale(small, (W, H))
        b1.fill((235, 235, 235), special_flags=pygame.BLEND_MULT)
        screen.blit(b1, (0, 0), special_flags=pygame.BLEND_ADD)
        tiny = pygame.transform.smoothscale(small, (W // 12, H // 12))
        b2 = pygame.transform.smoothscale(tiny, (W, H))
        b2.fill((190, 190, 190), special_flags=pygame.BLEND_MULT)
        screen.blit(b2, (0, 0), special_flags=pygame.BLEND_ADD)

        self._draw_core(screen)

    # --- anéis
    def _draw_ring(self, layer, rg, Rv, ph, t, g):
        n = rg.nseg
        th = rg.th0 + rg.spin * ph
        pts = np.stack([rg.r * np.cos(th), np.zeros(n + 1), rg.r * np.sin(th)], 1)
        R = Rv @ ry(rg.prec * ph) @ rx(rg.tx) @ rz(rg.tz)
        sx, sy, z = project(pts, R)
        zf = fade((z[:-1] + z[1:]) / 2)
        pulse = 1 + 0.25 * math.sin(t * 1.3 + rg.r * 5)
        cols = (rg.col[None, :] * (zf * rg.bright * pulse * g * 255.0)[:, None])
        cols = np.clip(cols, 0, 255).astype(int)
        m = rg.mask
        draw_lines(layer, sx[:-1][m], sy[:-1][m], sx[1:][m], sy[1:][m], cols[m], rg.width)
        if rg.ticks:
            idx = np.arange(0, n, 2)
            lens = np.where(idx % 8 == 0, 1.09, 1.04)[:, None]
            ox, oy, _ = project(pts[idx] * lens, R)
            draw_lines(layer, sx[idx], sy[idx], ox, oy, cols[idx])

    # --- arcos e raios
    def _draw_arcs(self, layer, A, R, ph, g):
        sx, sy, z = project(A.pts, R)
        lv = A.level(ph)
        zf = fade((z[:, :-1] + z[:, 1:]) / 2)
        c = A.col[:, None, :] * (lv[:, None, None] * zf[..., None] * (g * 255.0 * A.gain))
        cols = np.clip(c, 0, 255).astype(int).reshape(-1, 3)
        draw_lines(layer, sx[:, :-1].ravel(), sy[:, :-1].ravel(), sx[:, 1:].ravel(), sy[:, 1:].ravel(), cols)
        u = (self.spark_phase * A.spk + A.ph2) % 1.0
        f = u * (A.K - 1)
        i0 = np.clip(f.astype(int), 0, A.K - 2)
        fr = f - i0
        li = np.arange(A.L)
        px = sx[li, i0] * (1 - fr) + sx[li, i0 + 1] * fr
        py = sy[li, i0] * (1 - fr) + sy[li, i0 + 1] * fr
        pz = z[li, i0]
        br = np.clip(lv * fade(pz) * g * 1.2, 0, 1)
        for x, y, b in zip(px.tolist(), py.tolist(), br.tolist()):
            if b > 0.22:
                pygame.draw.circle(layer, (int(255 * b), int(235 * b), int(120 * b)), (x, y), 2)

    # --- órbitas com cometas
    def _draw_orbits(self, layer, Rv, ph, g):
        T = 30
        for ob in self.orbits:
            Ro = Rv @ ry(ob["prec"] * ph) @ ob["R0"]
            a = np.linspace(0, 2 * math.pi, 73)
            ell = np.stack([ob["a"] * np.cos(a), np.zeros(73), ob["b"] * np.sin(a)], 1)
            sx, sy, z = project(ell, Ro)
            zf = fade((z[:-1] + z[1:]) / 2)
            cols = np.clip(ob["col"][None, :] * (zf * 0.13 * g * 255)[:, None], 0, 255).astype(int)
            draw_lines(layer, sx[:-1], sy[:-1], sx[1:], sy[1:], cols)
            head = ob["phi0"] + ob["w"] * ph
            sgn = 1 if ob["w"] > 0 else -1
            ang = head - sgn * np.linspace(0, 1.5, T)
            pts = np.stack([ob["a"] * np.cos(ang), np.zeros(T), ob["b"] * np.sin(ang)], 1)
            sx, sy, z = project(pts, Ro)
            zf = fade((z[:-1] + z[1:]) / 2)
            tail = (1 - np.arange(T - 1) / (T - 1)) ** 1.6
            cols = np.clip(ob["col"][None, :] * (tail * zf * 1.1 * g * 255)[:, None], 0, 255).astype(int)
            draw_lines(layer, sx[:-1], sy[:-1], sx[1:], sy[1:], cols, 2)
            k = float(min(1.0, fade(z[0]) * g))
            pygame.draw.circle(layer, (int(255 * k), int(240 * k), int(140 * k)), (float(sx[0]), float(sy[0])), 3)

    # --- circuitos nas extremidades
    def _draw_circuits(self, layer, R, t, ph, g):
        sx, sy, z = project(self.c_pts, R)
        s = self.c_segs
        zf = fade((z[s[:, 0]] + z[s[:, 1]]) / 2)
        col = np.array([255, 170, 40]) * (zf * 0.75 * g)[:, None]
        cols = np.clip(col, 0, 255).astype(int)
        draw_lines(layer, sx[s[:, 0]], sy[s[:, 0]], sx[s[:, 1]], sy[s[:, 1]], cols)
        for i, nph in zip(self.c_nodes.tolist(), self.c_node_ph.tolist()):
            b = (0.55 + 0.45 * math.sin(ph * 1.5 + nph)) * float(fade(z[i])) * g
            b = min(1.0, b)
            pygame.draw.circle(layer, (int(255 * b), int(215 * b), int(90 * b)), (float(sx[i]), float(sy[i])), 2)

    # --- polígonos holográficos
    def _draw_polys(self, layer, R, ph, g):
        P = self.poly
        n = P["n"]
        ang = np.arange(n)[None, :] * (2 * math.pi / n) + P["spin"][:, None] * ph + P["off"][:, None]
        pts = (P["c"][:, None, :] + P["rad"][:, None, None] *
               (P["u"][:, None, :] * np.cos(ang)[..., None] + P["v"][:, None, :] * np.sin(ang)[..., None]))
        sx, sy, z = project(pts, R)
        cx, cy, cz = project(P["c"], R)
        for m in range(len(P["c"])):
            zf = float(fade(cz[m]))
            c = np.clip(np.array([255, 190, 45]) * (zf * 0.9 * g), 0, 255).astype(int).tolist()
            poly = list(zip(sx[m].tolist(), sy[m].tolist()))
            pygame.draw.lines(layer, c, True, poly, 1)
            if P["tri"][m]:
                pygame.draw.lines(layer, c, True, [poly[0], poly[2], poly[4]], 1)
            pygame.draw.circle(layer, c, (float(cx[m]), float(cy[m])), 2)
            ex, ey, _ = project(P["c"][m] / np.linalg.norm(P["c"][m]), R)
            dim = [int(v * 0.35) for v in c]
            pygame.draw.line(layer, dim, (float(cx[m]), float(cy[m])), (float(ex), float(ey)), 1)

    # --- centro luminoso
    def _draw_core(self, screen):
        lv = max(0.0, self.level)

        def glow(spr, size, k):
            s = max(2, int(size))
            img = pygame.transform.smoothscale(spr, (s, s))
            kk = int(max(0, min(255, 255 * k)))
            img.fill((kk, kk, kk), special_flags=pygame.BLEND_MULT)
            screen.blit(img, (CX - s // 2, CY - s // 2), special_flags=pygame.BLEND_ADD)

        glow(self.spr_halo, 620 * UI_SCALE * (0.75 + 0.45 * lv), 0.50 + 0.35 * lv)
        glow(self.spr_mid, 260 * UI_SCALE * (0.80 + 0.50 * lv), 0.70 + 0.30 * lv)
        glow(self.spr_hot, 110 * UI_SCALE * (0.85 + 0.60 * lv), 1.0)
        if lv > 1.0:
            glow(self.spr_hot, 90 * UI_SCALE * lv, min(1.0, lv - 0.8))
        pygame.draw.circle(screen, (255, 248, 205), (CX, CY), int((4 + 4 * lv) * UI_SCALE))

    # --- HUD
    def draw_hud(self, screen, demo):
        label = self.font_big.render("ESTADO: " + self.state.value, True, (255, 170, 40))
        screen.blit(label, (CX - label.get_width() // 2, H - 58))
        tip = "1 repouso   2 processando   3 respondendo   ESPAÇO demo %s   H ocultar" % ("ON" if demo else "OFF")
        t = self.font.render(tip, True, (150, 95, 25))
        screen.blit(t, (CX - t.get_width() // 2, H - 28))


def fake_voice(t, rng=np.random.default_rng(3)):
    word = 0.5 + 0.5 * math.sin(t * 2.3)
    gate = 1.0 if word > 0.28 else 0.12
    syl = abs(math.sin(t * 9.0 + math.sin(t * 1.3) * 2))
    return min(1.0, (0.25 + 0.75 * syl) * gate * (0.75 + 0.25 * rng.random()))


# ----------------------------------------------------------------------------
# INTEGRAÇÃO COM O JARVIS
# ----------------------------------------------------------------------------
class HologramWindow:
    """Roda o núcleo em uma janela pygame separada, sincronizada com o agente."""

    def __init__(self, size: int = 900):
        self.size = size
        self._orb: TechOrb | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._pending_state: str | None = None
        self._hud = True
        self._demo = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="JarvisHologram")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def set_state(self, state: str) -> None:
        self._pending_state = state
        if self._orb is not None:
            self._orb.set_state(state)

    def feed(self, amplitude: float) -> None:
        if self._orb is not None:
            self._orb.feed(amplitude)

    def _run(self) -> None:
        global W, H, CX, CY
        W = H = self.size
        CX = W // 2
        CY = H // 2
        pygame.init()
        screen = pygame.display.set_mode((W, H))
        pygame.display.set_caption("Jarvis · Núcleo Holográfico")
        clock = pygame.time.Clock()
        orb = TechOrb()
        self._orb = orb
        if self._pending_state:
            orb.set_state(self._pending_state)

        demo_t = 0.0
        cycle = [(State.IDLE, 2.5), (State.PROCESSING, 3.0), (State.RESPONDING, 6.0)]
        dragging = False

        while not self._stop.is_set():
            dt = min(clock.tick(FPS) / 1000.0, 0.05)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self._stop.set()
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        self._stop.set()
                    elif event.key == pygame.K_1:
                        self._demo = False; orb.set_state(State.IDLE)
                    elif event.key == pygame.K_2:
                        self._demo = False; orb.set_state(State.PROCESSING)
                    elif event.key == pygame.K_3:
                        self._demo = False; orb.set_state(State.RESPONDING)
                    elif event.key == pygame.K_SPACE:
                        self._demo = not self._demo; demo_t = 0.0
                    elif event.key == pygame.K_h:
                        self._hud = not self._hud
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    dragging = True
                elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                    dragging = False
                elif event.type == pygame.MOUSEMOTION and dragging:
                    orb.rotate(*event.rel)

            if self._demo:
                demo_t = (demo_t + dt) % sum(d for _, d in cycle)
                acc = 0.0
                for state, duration in cycle:
                    acc += duration
                    if demo_t < acc:
                        orb.set_state(state)
                        break
            if orb.state == State.RESPONDING:
                orb.feed(fake_voice(orb.t))

            orb.update(dt)
            orb.draw(screen)
            if self._hud:
                orb.draw_hud(screen, self._demo)
            pygame.display.flip()

        self._orb = None
        pygame.quit()


class HologramRenderer:
    """Renderiza o núcleo sem janela própria e entrega PNGs para o Flet."""

    def __init__(self, size: int = 460, fps: int = 15, headless: bool = False):
        self.size = size
        self.fps = fps
        self.headless = headless  # True no Android: não abre janela de display
        self._orb: TechOrb | None = None
        self._frame = b""
        self._frame_small = b""
        self._frame_id = 0               # sobe a cada quadro novo: a UI só reenvia se mudou
        self._active = threading.Event()  # limpo = pausado (janela minimizada)
        self._active.set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending_state: str | None = None
        self._pending_feed = 0.0
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="JarvisHologramRenderer")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._active.set()  # acorda a thread caso esteja pausada, para ela encerrar

    def pause(self) -> None:
        """Para de renderizar (economiza CPU com a janela minimizada)."""
        self._active.clear()

    def resume(self) -> None:
        self._active.set()

    @property
    def frame_id(self) -> int:
        return self._frame_id

    def set_state(self, state: str) -> None:
        with self._lock:
            self._pending_state = state

    def feed(self, amplitude: float) -> None:
        with self._lock:
            self._pending_feed = max(self._pending_feed, float(amplitude))

    @property
    def frame(self) -> bytes:
        return self._frame

    @property
    def frame_small(self) -> bytes:
        return self._frame_small

    def _run(self) -> None:
        global W, H, CX, CY, SCALE, UI_SCALE
        os.environ["SDL_VIDEODRIVER"] = "dummy"
        W = H = self.size
        CX = CY = self.size // 2
        SCALE = 205.0 * self.size / 900.0
        UI_SCALE = self.size / 900.0

        pygame.init()
        if not self.headless:
            pygame.display.set_mode((1, 1))
        orb = TechOrb()
        self._orb = orb
        screen = pygame.Surface((W, H)).convert()
        if self._pending_state:
            orb.set_state(self._pending_state)

        interval = 1.0 / self.fps
        last_tick = time.monotonic()
        try:
            while not self._stop.is_set():
                if not self._active.is_set():
                    self._active.wait(0.25)
                    last_tick = time.monotonic()  # não acumula dt gigante ao voltar
                    continue
                started = time.monotonic()
                # Lê e zera sob lock: antes, um set_state() feito pela interface entre a
                # leitura e o "= None" era perdido e o núcleo ficava no estado errado.
                with self._lock:
                    state, self._pending_state = self._pending_state, None
                    feed, self._pending_feed = self._pending_feed, 0.0
                if state:
                    orb.set_state(state)
                if feed:
                    orb.feed(feed)
                # dt real: se o frame demorar, a animação não fica em câmera lenta.
                dt = min(max(started - last_tick, 0.001), 0.1)
                last_tick = started
                orb.update(dt)
                orb.draw(screen)

                # Converte o fundo preto em transparência: o brilho vira alpha.
                rgb = np.asarray(pygame.surfarray.array3d(screen), dtype=np.uint8)
                alpha = np.clip(rgb.max(axis=2).astype(np.float32) * 1.7, 0, 255).astype(np.uint8)
                rgba = pygame.Surface((W, H), pygame.SRCALPHA)
                pygame.surfarray.pixels3d(rgba)[:] = rgb
                pygame.surfarray.pixels_alpha(rgba)[:] = alpha

                buffer = io.BytesIO()
                pygame.image.save(rgba, buffer, "PNG")
                self._frame = buffer.getvalue()

                # Miniatura gerada aqui: evita enviar o PNG grande duas vezes.
                small = pygame.transform.smoothscale(rgba, (150, 150))
                small_buffer = io.BytesIO()
                pygame.image.save(small, small_buffer, "PNG")
                self._frame_small = small_buffer.getvalue()
                self._frame_id += 1

                elapsed = time.monotonic() - started
                if elapsed < interval:
                    self._stop.wait(interval - elapsed)
        except Exception:
            # Sem isso, qualquer falha encerrava a thread e o núcleo ficava
            # congelado para sempre, sem log e sem recuperação.
            logging.exception("Renderer do núcleo holográfico falhou")
        finally:
            self._orb = None


if __name__ == "__main__":
    HologramWindow().start()
    try:
        while True:
            import time
            time.sleep(1)
    except KeyboardInterrupt:
        pass
