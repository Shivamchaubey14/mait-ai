/**
 * The face mesh, drawn over the actual photo on a <canvas>.
 *
 * Built from the landmarks the engine found on *this* face and MediaPipe's own triangulation of
 * them, never a template: points light up from the forehead down to the chin, edges draw
 * themselves from point to point, a beam sweeps the face, a ring turns around it, and small
 * lights travel the finished mesh while the check is still running. When the verdict lands the
 * mesh settles and the face outline is redrawn in the verdict's colour.
 *
 * One requestAnimationFrame loop, every frame drawn as a handful of batched paths — no DOM work
 * per frame. With reduced motion asked for, the finished mesh is drawn once, still.
 */

(function (MaitAI) {
  'use strict';

  const EDGE_DRAW_S = 0.35;
  const REVEAL_START_S = 0.7;
  const REVEAL_SPAN_S = 2.2;
  const TRAVELERS = 16;

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function createRenderer(canvas, img) {
    const ctx = canvas.getContext('2d');
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const colors = {
      line: token('--color-info'),
      dot: token('--color-surface'),
      good: token('--color-primary'),
      bad: token('--color-error'),
      warn: token('--color-warning'),
    };

    let w = 0;
    let h = 0;
    let dpr = 1;
    let mode = 'idle';
    let face = null;
    let result = null;
    let resultAt = 0;
    let t0 = performance.now();
    let raf = 0;
    let running = false;

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = img.clientWidth;
      h = img.clientHeight;
      canvas.width = Math.max(1, Math.round(w * dpr));
      canvas.height = Math.max(1, Math.round(h * dpr));
      canvas.style.width = w + 'px';
      canvas.style.height = h + 'px';
      if (reduced) {
        paint(performance.now());
      }
    }

    const observer = new ResizeObserver(resize);
    observer.observe(img);

    function now() {
      return performance.now();
    }

    // ----------------------------------------------------------------------------------------
    // Inputs
    // ----------------------------------------------------------------------------------------
    function setFace(landmarks, tesselation, ovalConnections) {
      const pts = landmarks.map(function (p) {
        return { x: p.x, y: p.y };
      });
      const n = pts.length;
      let minX = 1;
      let maxX = 0;
      let minY = 1;
      let maxY = 0;
      pts.forEach(function (p) {
        minX = Math.min(minX, p.x);
        maxX = Math.max(maxX, p.x);
        minY = Math.min(minY, p.y);
        maxY = Math.max(maxY, p.y);
      });

      // Top to bottom: forehead, brows, eyes, nose, cheeks, mouth, jaw, chin.
      const reveal = new Float32Array(n);
      pts
        .map(function (_p, i) {
          return i;
        })
        .sort(function (a, b) {
          return pts[a].y - pts[b].y;
        })
        .forEach(function (index, rank) {
          reveal[index] = REVEAL_START_S + (rank / n) * REVEAL_SPAN_S;
        });

      const edges = tesselation.map(function (c) {
        return { a: c.start, b: c.end, at: Math.max(reveal[c.start], reveal[c.end]) + 0.12 };
      });

      const oval = ovalConnections.map(function (c) {
        return [c.start, c.end];
      });

      // Particles that gather onto the face outline at the start.
      const particles = [];
      oval.forEach(function (pair) {
        for (let k = 0; k < 3; k += 1) {
          const angle = Math.random() * Math.PI * 2;
          particles.push({
            to: pair[0],
            dx: Math.cos(angle) * (0.06 + Math.random() * 0.1),
            dy: Math.sin(angle) * (0.06 + Math.random() * 0.1),
            delay: Math.random() * 0.5,
          });
        }
      });

      const travelers = [];
      for (let k = 0; k < TRAVELERS; k += 1) {
        travelers.push(newTraveler(edges.length));
      }

      face = {
        pts: pts,
        reveal: reveal,
        edges: edges,
        oval: oval,
        particles: particles,
        travelers: travelers,
        box: { x: minX, y: minY, w: maxX - minX, h: maxY - minY },
      };
      mode = 'face';
      t0 = now();
      kick();
    }

    function newTraveler(edgeCount) {
      return {
        edge: Math.floor(Math.random() * edgeCount),
        p: Math.random(),
        speed: 0.6 + Math.random() * 1.2,
        reverse: Math.random() < 0.5,
      };
    }

    function setNoFace() {
      face = null;
      mode = 'noface';
      t0 = now();
      kick();
    }

    function setResult(kind) {
      result = kind;
      resultAt = now();
      kick();
    }

    // ----------------------------------------------------------------------------------------
    // Drawing
    // ----------------------------------------------------------------------------------------
    function brackets(x, y, bw, bh, color, alpha) {
      const l = Math.max(10, Math.min(bw, bh) * 0.16);
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x, y + l);
      ctx.lineTo(x, y);
      ctx.lineTo(x + l, y);
      ctx.moveTo(x + bw - l, y);
      ctx.lineTo(x + bw, y);
      ctx.lineTo(x + bw, y + l);
      ctx.moveTo(x + bw, y + bh - l);
      ctx.lineTo(x + bw, y + bh);
      ctx.lineTo(x + bw - l, y + bh);
      ctx.moveTo(x + l, y + bh);
      ctx.lineTo(x, y + bh);
      ctx.lineTo(x, y + bh - l);
      ctx.stroke();
    }

    function beam(x, y, bw, bh, t) {
      const pos = y + bh * (0.5 + 0.5 * Math.sin(t * 1.3 - Math.PI / 2));
      const glow = ctx.createLinearGradient(0, pos - 26, 0, pos);
      glow.addColorStop(0, 'transparent');
      glow.addColorStop(1, colors.line);
      ctx.globalAlpha = 0.22;
      ctx.fillStyle = glow;
      ctx.fillRect(x, pos - 26, bw, 26);
      ctx.globalAlpha = 0.9;
      ctx.fillStyle = colors.line;
      ctx.fillRect(x, pos - 1, bw, 2);
    }

    function ring(cx, cy, r, t, color) {
      ctx.globalAlpha = 0.45;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.setLineDash([4, 7]);
      ctx.beginPath();
      ctx.arc(cx, cy, r, t * 0.5, t * 0.5 + Math.PI * 1.6);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.globalAlpha = 0.25;
      ctx.beginPath();
      ctx.arc(cx, cy, r * 1.08, -t * 0.35, -t * 0.35 + Math.PI * 0.7);
      ctx.stroke();
    }

    function resultColor() {
      if (result === 'success') {
        return colors.good;
      }
      if (result === 'fail') {
        return colors.bad;
      }
      if (result === 'warn') {
        return colors.warn;
      }
      return colors.line;
    }

    function drawFace(t, tr) {
      const pts = face.pts;
      const X = function (i) {
        return pts[i].x * w;
      };
      const Y = function (i) {
        return pts[i].y * h;
      };
      const pad = 0.14;
      const bx = (face.box.x - face.box.w * pad) * w;
      const by = (face.box.y - face.box.h * pad) * h;
      const bw = face.box.w * (1 + 2 * pad) * w;
      const bh = face.box.h * (1 + 2 * pad) * h;
      const settled = result ? Math.min(1, tr / 1.0) : 0;
      const meshAlpha = 0.7 - settled * 0.45;

      // Corner brackets close in around the face.
      const grow = Math.max(0, 1 - t / 0.6);
      const gx = bx - bw * 0.15 * grow;
      const gy = by - bh * 0.15 * grow;
      brackets(gx, gy, bw * (1 + 0.3 * grow), bh * (1 + 0.3 * grow), resultColor(), 0.95);

      if (!result) {
        ring(bx + bw / 2, by + bh / 2, Math.max(bw, bh) * 0.62, t, colors.line);
      }

      // Particles gathering onto the outline.
      if (t < 1.8) {
        ctx.fillStyle = colors.line;
        face.particles.forEach(function (p) {
          const k = Math.min(1, Math.max(0, (t - p.delay) / 1.0));
          if (k <= 0 || k >= 1) {
            return;
          }
          const ease = 1 - Math.pow(1 - k, 3);
          const px = (pts[p.to].x + p.dx * (1 - ease)) * w;
          const py = (pts[p.to].y + p.dy * (1 - ease)) * h;
          ctx.globalAlpha = 0.9 * (1 - Math.abs(0.5 - k));
          ctx.fillRect(px - 1, py - 1, 2, 2);
        });
      }

      // Edges: the finished ones in one path, the ones being drawn grow from point to point.
      ctx.strokeStyle = colors.line;
      ctx.lineWidth = 0.7;
      ctx.globalAlpha = meshAlpha * 0.65;
      ctx.beginPath();
      const growing = [];
      face.edges.forEach(function (e) {
        if (t >= e.at + EDGE_DRAW_S) {
          ctx.moveTo(X(e.a), Y(e.a));
          ctx.lineTo(X(e.b), Y(e.b));
        } else if (t >= e.at) {
          growing.push(e);
        }
      });
      ctx.stroke();
      if (growing.length) {
        ctx.globalAlpha = Math.min(1, meshAlpha + 0.25);
        ctx.beginPath();
        growing.forEach(function (e) {
          const k = (t - e.at) / EDGE_DRAW_S;
          ctx.moveTo(X(e.a), Y(e.a));
          ctx.lineTo(X(e.a) + (X(e.b) - X(e.a)) * k, Y(e.a) + (Y(e.b) - Y(e.a)) * k);
        });
        ctx.stroke();
      }

      // Points: lit ones pulse softly; the newest flare as they appear.
      ctx.fillStyle = colors.dot;
      const fresh = [];
      for (let i = 0; i < pts.length; i += 1) {
        const age = t - face.reveal[i];
        if (age < 0) {
          continue;
        }
        if (age < 0.3) {
          fresh.push(i);
          continue;
        }
        const pulse = reduced || result ? 0.8 : 0.55 + 0.45 * Math.sin(t * 2.4 + i * 0.7);
        ctx.globalAlpha = pulse * (0.9 - settled * 0.5);
        ctx.fillRect(X(i) - 0.9, Y(i) - 0.9, 1.8, 1.8);
      }
      if (fresh.length) {
        ctx.fillStyle = colors.line;
        ctx.globalAlpha = 0.9;
        ctx.beginPath();
        fresh.forEach(function (i) {
          ctx.moveTo(X(i) + 2.6, Y(i));
          ctx.arc(X(i), Y(i), 2.6, 0, Math.PI * 2);
        });
        ctx.fill();
      }

      // Lights travelling the finished mesh, with a short trail, while the check runs.
      if (!result && !reduced && t > REVEAL_START_S + REVEAL_SPAN_S + EDGE_DRAW_S) {
        face.travelers.forEach(function (tv, k) {
          tv.p += tv.speed / 60;
          if (tv.p >= 1) {
            face.travelers[k] = newTraveler(face.edges.length);
            face.travelers[k].p = 0;
            return;
          }
          const e = face.edges[tv.edge];
          const a = tv.reverse ? e.b : e.a;
          const b = tv.reverse ? e.a : e.b;
          const x = X(a) + (X(b) - X(a)) * tv.p;
          const y = Y(a) + (Y(b) - Y(a)) * tv.p;
          const tail = Math.max(0, tv.p - 0.35);
          ctx.globalAlpha = 0.85;
          ctx.strokeStyle = colors.dot;
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.moveTo(X(a) + (X(b) - X(a)) * tail, Y(a) + (Y(b) - Y(a)) * tail);
          ctx.lineTo(x, y);
          ctx.stroke();
          ctx.fillStyle = colors.dot;
          ctx.fillRect(x - 1.4, y - 1.4, 2.8, 2.8);
        });
      }

      if (!result && !reduced && t > 0.5) {
        beam(bx, by, bw, bh, t);
      }

      // The verdict: the face outline redrawn in its colour.
      if (result) {
        const k = reduced ? 1 : Math.min(1, tr / 0.9);
        const count = Math.ceil(face.oval.length * k);
        ctx.globalAlpha = 1;
        ctx.strokeStyle = resultColor();
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        for (let i = 0; i < count; i += 1) {
          const pair = face.oval[i];
          ctx.moveTo(X(pair[0]), Y(pair[0]));
          ctx.lineTo(X(pair[1]), Y(pair[1]));
        }
        ctx.stroke();
      }
    }

    function drawFrame(t, tr) {
      const m = Math.min(w, h) * 0.06;
      brackets(m, m, w - 2 * m, h - 2 * m, resultColor(), 0.9);
      if (!result) {
        ring(w / 2, h / 2, Math.min(w, h) * 0.32, t, colors.line);
        if (!reduced) {
          beam(m, m, w - 2 * m, h - 2 * m, t);
        }
      } else {
        ctx.globalAlpha = Math.min(1, tr / 0.6) * 0.9;
        ctx.strokeStyle = resultColor();
        ctx.lineWidth = 2;
        ctx.strokeRect(m, m, w - 2 * m, h - 2 * m);
      }
    }

    function paint(stamp) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      // With reduced motion the finished state is shown at once.
      const t = reduced ? 60 : (stamp - t0) / 1000;
      const tr = result ? (reduced ? 60 : (stamp - resultAt) / 1000) : 0;
      if (mode === 'face' && face) {
        drawFace(t, tr);
      } else if (mode === 'noface') {
        drawFrame(t, tr);
      }
      ctx.globalAlpha = 1;
    }

    function loop(stamp) {
      paint(stamp);
      // Keep going while anything moves; stop once a verdict has finished settling.
      const settledFor = result ? (stamp - resultAt) / 1000 : 0;
      if (!reduced && running && !(result && settledFor > 1.5)) {
        raf = window.requestAnimationFrame(loop);
      } else {
        running = false;
      }
    }

    function kick() {
      if (reduced) {
        paint(now());
        return;
      }
      if (!running) {
        running = true;
        raf = window.requestAnimationFrame(loop);
      }
    }

    function destroy() {
      running = false;
      window.cancelAnimationFrame(raf);
      observer.disconnect();
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }

    resize();
    return { setFace: setFace, setNoFace: setNoFace, setResult: setResult, destroy: destroy };
  }

  MaitAI.MeshRenderer = { create: createRenderer };
})(window.MaitAI);
