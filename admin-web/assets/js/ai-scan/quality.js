/**
 * Measurements, not opinions: brightness, exposure, contrast and sharpness of the photo, and the
 * size, position and turn of each face the engine found.
 *
 * Computed on a small downscaled copy in a canvas (the photo is never sent anywhere from here).
 * The thresholds are deliberately plain and are reported with the measured value beside them, so
 * a reviewer sees "sharpness 41 (blurry below 60)" rather than a verdict with nothing behind it.
 */

(function (MaitAI) {
  'use strict';

  const SAMPLE_EDGE = 320;

  const LIMITS = {
    darkMean: 60,
    darkShare: 0.55,
    brightShare: 0.25,
    lowContrast: 32,
    blurry: 60,
    // A face this large a share of the frame is a close-up held at arm's length: the shape of
    // a selfie. A technician photographed working at an animal fills far less of it.
    closeUpFace: 0.05,
  };

  // MediaPipe face-mesh landmark indices.
  const LEFT_EYE_OUTER = 33;
  const RIGHT_EYE_OUTER = 263;
  const NOSE_TIP = 1;
  const LEFT_CHEEK = 234;
  const RIGHT_CHEEK = 454;

  function grey(image) {
    const scale = Math.min(1, SAMPLE_EDGE / Math.max(image.naturalWidth, image.naturalHeight));
    const w = Math.max(1, Math.round(image.naturalWidth * scale));
    const h = Math.max(1, Math.round(image.naturalHeight * scale));
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(image, 0, 0, w, h);
    const rgba = ctx.getImageData(0, 0, w, h).data;
    const luma = new Float32Array(w * h);
    for (let i = 0, j = 0; i < rgba.length; i += 4, j += 1) {
      luma[j] = 0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2];
    }
    return { luma: luma, w: w, h: h };
  }

  /** Brightness, exposure, contrast and sharpness of the whole photo. */
  function image(img) {
    const g = grey(img);
    const n = g.luma.length;
    let sum = 0;
    let dark = 0;
    let bright = 0;
    for (let i = 0; i < n; i += 1) {
      const v = g.luma[i];
      sum += v;
      if (v < 35) {
        dark += 1;
      } else if (v > 245) {
        bright += 1;
      }
    }
    const mean = sum / n;
    let variance = 0;
    for (let i = 0; i < n; i += 1) {
      variance += (g.luma[i] - mean) * (g.luma[i] - mean);
    }
    const contrast = Math.sqrt(variance / n);

    // Sharpness: variance of the 4-neighbour Laplacian. Edges make it large; blur flattens it.
    let lapSum = 0;
    let lapSq = 0;
    let count = 0;
    for (let y = 1; y < g.h - 1; y += 1) {
      for (let x = 1; x < g.w - 1; x += 1) {
        const i = y * g.w + x;
        const lap =
          4 * g.luma[i] - g.luma[i - 1] - g.luma[i + 1] - g.luma[i - g.w] - g.luma[i + g.w];
        lapSum += lap;
        lapSq += lap * lap;
        count += 1;
      }
    }
    const lapMean = count ? lapSum / count : 0;
    const sharpness = count ? lapSq / count - lapMean * lapMean : 0;

    const issues = [];
    if (mean < LIMITS.darkMean || dark / n > LIMITS.darkShare) {
      issues.push({ code: 'dark', text: 'Too dark to read clearly' });
    }
    if (bright / n > LIMITS.brightShare) {
      issues.push({ code: 'overexposed', text: 'Overexposed — bright areas are washed out' });
    }
    if (contrast < LIMITS.lowContrast) {
      issues.push({ code: 'hazy', text: 'Low contrast — hazy or washed out' });
    }
    if (sharpness < LIMITS.blurry) {
      issues.push({ code: 'blurry', text: 'Blurred — not sharp enough' });
    }
    return {
      brightness: Math.round(mean),
      contrast: Math.round(contrast),
      sharpness: Math.round(sharpness),
      darkShare: dark / n,
      brightShare: bright / n,
      issues: issues,
      limits: LIMITS,
    };
  }

  /** Where one face sits and how it is turned, from its landmarks (normalised 0–1). */
  function face(points) {
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    let outside = 0;
    points.forEach(function (p) {
      minX = Math.min(minX, p.x);
      maxX = Math.max(maxX, p.x);
      minY = Math.min(minY, p.y);
      maxY = Math.max(maxY, p.y);
      if (p.x < 0 || p.x > 1 || p.y < 0 || p.y > 1) {
        outside += 1;
      }
    });
    const left = points[LEFT_EYE_OUTER];
    const right = points[RIGHT_EYE_OUTER];
    const nose = points[NOSE_TIP];
    const cheekL = points[LEFT_CHEEK];
    const cheekR = points[RIGHT_CHEEK];
    const roll = (Math.atan2(right.y - left.y, right.x - left.x) * 180) / Math.PI;
    const width = Math.abs(cheekR.x - cheekL.x) || 1e-6;
    const yaw = ((nose.x - (cheekL.x + cheekR.x) / 2) / width) * 90;
    const box = {
      x: Math.max(0, minX),
      y: Math.max(0, minY),
      w: Math.min(1, maxX) - Math.max(0, minX),
      h: Math.min(1, maxY) - Math.max(0, minY),
    };
    const area = Math.max(0, box.w) * Math.max(0, box.h);
    return {
      box: box,
      area: area,
      roll: Math.round(Math.abs(roll) > 90 ? 180 - Math.abs(roll) : roll),
      yaw: Math.round(yaw),
      partial: outside / points.length > 0.04,
      closeUp: area >= LIMITS.closeUpFace,
    };
  }

  MaitAI.imageQuality = { image: image, face: face, LIMITS: LIMITS };
})(window.MaitAI);
