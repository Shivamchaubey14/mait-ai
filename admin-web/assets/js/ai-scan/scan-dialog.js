/**
 * The AI photo analysis: camera or chosen photo → frozen photo → face mesh, measurements and the
 * server's AI proof check, stage by stage → an honest verdict.
 *
 * Two entries:
 *
 * * `openCamera()` / `openPicker()` — an admin checks a new photo. The photo is sent to this
 *   dairy's own server for the same check a Mait's upload gets (`photo-check/`, nothing stored),
 *   while the face mesh and the quality measurements are computed in this browser.
 * * `openStored(row)` — replays the analysis on a photo that failed the selfie check. The verdict
 *   is the one recorded at upload, and says so.
 *
 * What this never does: report a pass the server did not give (offline, timed out, model down
 * are all "not verified"), or claim liveness from a single still photo.
 */

(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;
  const api = MaitAI.api;
  const esc = ui.escapeHtml;

  const MAX_UPLOAD = 10 * 1024 * 1024;
  const UPLOAD_EDGE = 2048;
  const TYPES = ['image/jpeg', 'image/png', 'image/webp'];
  const SERVER_TIMEOUT_MS = 100000;
  const CONSENT_KEY = 'maitai.aiscan.consent';
  const ITEMS = { technician: 'Mait', gloves: 'Gloves', ai_gun: 'AI gun', animal: 'Animal' };

  const ICON =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';

  let dialog = null;
  let $d = null;
  let stages = null;
  let renderer = null;
  let objectUrl = null;
  let runId = 0;
  let ticker = null;
  let facing = 'environment';
  let session = null;

  function el(name) {
    return $d.find('[data-as="' + name + '"]');
  }

  // ------------------------------------------------------------------------------------------
  // Build
  // ------------------------------------------------------------------------------------------
  function build() {
    dialog = document.createElement('dialog');
    dialog.className = 'aiscan';
    dialog.id = 'aiscan';
    dialog.setAttribute('aria-labelledby', 'aiscan-title');
    dialog.innerHTML =
      '<div class="aiscan__shell">' +
      '<header class="aiscan__head">' +
      '<div>' +
      '<p class="aiscan__eyebrow">AI vision · proof-photo check</p>' +
      '<h2 class="aiscan__title" id="aiscan-title" data-as="title">AI Facial Analysis</h2>' +
      '<p class="aiscan__sub" data-as="sub"></p>' +
      '</div>' +
      '<button class="aiscan__close" type="button" data-as="close" aria-label="Close">' +
      ICON +
      '<path d="M18 6 6 18M6 6l12 12" /></svg></button>' +
      '</header>' +
      // Consent and privacy, before a new photo of a person is processed.
      '<section class="aiscan__view aiscan__consent" data-view="consent">' +
      '<h3>Before you check a photo</h3>' +
      '<ul>' +
      '<li>The face points and the mesh are measured <strong>in this browser only</strong>. ' +
      'They are never saved or sent anywhere.</li>' +
      '<li>The photo is sent to <strong>this dairy’s own server</strong> for the AI proof ' +
      'check, over the portal’s secure connection. It is checked and <strong>not stored' +
      '</strong>.</li>' +
      '<li>This does not identify who the person is, and a single still photo cannot prove ' +
      'liveness.</li>' +
      '<li>If the photo shows someone, make sure they know it is being checked.</li>' +
      '</ul>' +
      '<div class="aiscan__actions">' +
      '<button class="btn btn--primary" type="button" data-as="consent-ok">I understand, continue</button>' +
      '<button class="btn btn--soft" type="button" data-as="consent-cancel">Cancel</button>' +
      '</div>' +
      '</section>' +
      // The camera.
      '<section class="aiscan__view" data-view="camera">' +
      '<div class="aiscan__camera">' +
      '<video data-as="video" playsinline muted></video>' +
      '<span class="aiscan__guide" aria-hidden="true"></span>' +
      '</div>' +
      '<p class="aiscan__hint">Frame the whole scene in one photo: the Mait, a gloved hand, ' +
      'the AI gun and the animal.</p>' +
      '<p class="aiscan__error" data-as="camera-error" role="alert" hidden></p>' +
      '<div class="aiscan__controls">' +
      '<button class="btn btn--soft" type="button" data-as="flip">Switch camera</button>' +
      '<button class="aiscan__shutter" type="button" data-as="shoot" ' +
      'aria-label="Take the photo"></button>' +
      '<button class="btn btn--soft" type="button" data-as="choose">Choose a photo</button>' +
      '</div>' +
      '</section>' +
      // The analysis.
      '<section class="aiscan__view aiscan__analysis" data-view="analysis">' +
      '<div class="aiscan__viewport">' +
      '<div class="aiscan__frame">' +
      '<img data-as="photo" alt="The photo being analysed" />' +
      '<canvas data-as="mesh" aria-hidden="true"></canvas>' +
      '</div>' +
      '<ul class="aiscan__hud" data-as="hud" aria-label="Measurements"></ul>' +
      '</div>' +
      '<div class="aiscan__panel">' +
      '<div class="aiscan__progress">' +
      '<div class="aiscan__bar" role="progressbar" aria-label="Verification progress" ' +
      'aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" data-as="bar"><span></span></div>' +
      '<span class="aiscan__pct" data-as="pct">0%</span>' +
      '</div>' +
      '<p class="aiscan__status" data-as="status" role="status" aria-live="polite"></p>' +
      '<ol class="aiscan__stages" data-as="stages"></ol>' +
      '<div class="aiscan__result" data-as="result" hidden></div>' +
      '<div class="aiscan__actions">' +
      '<button class="btn btn--primary" type="button" data-as="retry" hidden>Retry verification</button>' +
      '<button class="btn btn--soft" type="button" data-as="retake" hidden>Retake photo</button>' +
      '<button class="btn btn--soft" type="button" data-as="full" hidden>View full photo</button>' +
      '<button class="btn btn--soft" type="button" data-as="evidence" hidden>Open evidence</button>' +
      '</div>' +
      '</div>' +
      '</section>' +
      '<p class="aiscan__privacy">Face points are measured in this browser and discarded when ' +
      'this closes. Liveness is not claimed from a still photo.</p>' +
      '<input type="file" data-as="file" accept="image/jpeg,image/png,image/webp" hidden />' +
      '</div>';
    document.body.appendChild(dialog);
    $d = $(dialog);
    stages = MaitAI.ScanStages.create(el('stages'), el('bar'), el('pct'), el('status'));
    bind();
  }

  function view(name) {
    $d.find('[data-view]').prop('hidden', true);
    $d.find('[data-view="' + name + '"]').prop('hidden', false);
    $d.attr('data-mode', name);
  }

  function show() {
    if (!dialog) {
      build();
    }
    if (!dialog.open) {
      dialog.showModal();
    }
  }

  function heading(title, sub) {
    el('title').text(title);
    el('sub').text(sub || '');
  }

  // ------------------------------------------------------------------------------------------
  // Consent, camera, picker
  // ------------------------------------------------------------------------------------------
  function consented() {
    return sessionStorage.getItem(CONSENT_KEY) === 'yes';
  }

  function withConsent(next) {
    if (consented()) {
      next();
      return;
    }
    show();
    heading('Check a photo with AI', 'How this photo is handled');
    view('consent');
    session = { afterConsent: next };
  }

  function openCamera() {
    withConsent(function () {
      show();
      startCamera();
    });
  }

  function openPicker() {
    if (!dialog) {
      build();
    }
    withConsent(function () {
      el('file').val('').trigger('click');
    });
  }

  function startCamera() {
    cleanupRun();
    heading('Take a proof photo', 'Point the camera at the whole scene, then capture.');
    view('camera');
    el('camera-error').prop('hidden', true).text('');
    el('shoot').prop('disabled', true);
    MaitAI.camera
      .open(el('video')[0], facing)
      .then(function () {
        el('shoot').prop('disabled', false);
      })
      .catch(function (error) {
        el('camera-error').prop('hidden', false).text(error.message);
      });
  }

  function chosen(file) {
    if (!file) {
      return;
    }
    show();
    if (TYPES.indexOf(file.type) === -1) {
      heading('This photo cannot be read here', '');
      view('analysis');
      resetAnalysis();
      showResult(
        'warn',
        '<p>' +
          esc(
            /heic|heif/i.test(file.type || file.name)
              ? 'HEIC photos (iPhone default) cannot be read by the browser. Choose a JPEG, PNG or WebP photo.'
              : 'Choose a JPEG, PNG or WebP photo.'
          ) +
          '</p>'
      );
      el('retake').prop('hidden', false).text('Choose another photo');
      session = { origin: 'file' };
      return;
    }
    analyse({ blob: file, origin: 'file' });
  }

  // ------------------------------------------------------------------------------------------
  // The analysis
  // ------------------------------------------------------------------------------------------
  function cleanupRun() {
    runId += 1;
    clearInterval(ticker);
    ticker = null;
    if (renderer) {
      renderer.destroy();
      renderer = null;
    }
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }
  }

  function resetAnalysis() {
    el('result').prop('hidden', true).empty();
    el('hud').empty();
    el('retry').prop('hidden', true);
    el('retake').prop('hidden', true).text('Retake photo');
    el('full').prop('hidden', true);
    el('evidence').prop('hidden', true);
    $d.removeAttr('data-result');
    stages.define([
      { id: 'engine', label: 'Initialising AI vision engine' },
      { id: 'face', label: 'Detecting face' },
      { id: 'landmarks', label: 'Mapping facial landmarks' },
      { id: 'geometry', label: 'Analysing facial geometry' },
      { id: 'quality', label: 'Checking image quality' },
      { id: 'proof', label: 'AI proof check — Mait · gloves · AI gun · animal', weight: 4 },
      { id: 'liveness', label: 'Liveness verification' },
      { id: 'complete', label: 'Verification complete' },
    ]);
  }

  function hud(items) {
    el('hud').html(
      items
        .map(function (item) {
          return '<li><span>' + esc(item[0]) + '</span><strong>' + esc(item[1]) + '</strong></li>';
        })
        .join('')
    );
  }

  async function analyse(source) {
    MaitAI.camera.stop();
    cleanupRun();
    const run = runId;
    session = source;
    show();
    view('analysis');
    resetAnalysis();
    heading('AI Facial Analysis in Progress', 'Our AI vision system is analysing this photo');

    const img = el('photo')[0];
    if (source.blob) {
      objectUrl = URL.createObjectURL(source.blob);
      img.src = objectUrl;
    } else {
      img.src = source.url;
    }
    try {
      await img.decode();
    } catch (_error) {
      if (run !== runId) {
        return;
      }
      stages.set(
        'engine',
        'failed',
        'The photo could not be opened.',
        'The photo could not be opened.'
      );
      heading('This photo could not be opened', 'Try another photo.');
      el('retake').prop('hidden', !source.blob);
      return;
    }
    if (run !== runId) {
      return;
    }
    renderer = MaitAI.MeshRenderer.create(el('mesh')[0], img);
    if (source.stored) {
      el('full').prop('hidden', false);
      el('evidence').prop('hidden', !source.onEvidence);
    }

    // The server's check is the slow part: start it at once, beside the local work.
    const server = proofCheck(source, run);
    const local = await localAnalysis(img, run);
    if (run !== runId) {
      return;
    }
    stages.set(
      'liveness',
      'info',
      'A single still photo cannot prove a live person, so liveness is not verified.'
    );
    source.local = local;
    const verdict = await server;
    if (run !== runId) {
      return;
    }
    finish(verdict, local);
  }

  async function localAnalysis(img, run) {
    const out = { engine: false, faces: 0, face: null, quality: null };
    stages.set('engine', 'processing', '', 'Initialising AI vision engine');
    try {
      await MaitAI.faceEngine.load();
      out.engine = true;
      stages.set('engine', 'done', 'Running on this device');
    } catch (error) {
      if (run !== runId) {
        return out;
      }
      stages.set('engine', 'failed', error.message || 'The vision engine could not start.');
      ['face', 'landmarks', 'geometry'].forEach(function (id) {
        stages.set(id, 'skipped', 'Vision engine unavailable');
      });
      renderer.setNoFace();
    }
    if (run !== runId) {
      return out;
    }

    if (out.engine) {
      stages.set('face', 'processing', '', 'Locating faces');
      let found = null;
      try {
        found = await MaitAI.faceEngine.detect(img);
      } catch (_error) {
        found = null;
      }
      if (run !== runId) {
        return out;
      }
      if (!found) {
        stages.set('face', 'failed', 'Face detection did not run on this photo.');
        stages.set('landmarks', 'skipped', 'No face data');
        stages.set('geometry', 'skipped', 'No face data');
        renderer.setNoFace();
      } else if (!found.faces.length) {
        stages.set('face', 'done', 'No face in the photo');
        stages.set('landmarks', 'skipped', 'No face to map');
        stages.set('geometry', 'skipped', 'No face to measure', 'Scanning the whole frame');
        renderer.setNoFace();
      } else {
        out.faces = found.faces.length;
        stages.set(
          'face',
          'done',
          out.faces === 1 ? '1 face found' : out.faces + ' faces found — mapping the largest'
        );
        stages.set('landmarks', 'processing', '', 'Locating facial landmarks');
        renderer.setFace(found.faces[0], found.tesselation, found.oval);
        stages.set(
          'landmarks',
          'done',
          found.faces[0].length + ' points mapped',
          'Building facial geometry map'
        );
        stages.set('geometry', 'processing', '', 'Analysing facial geometry');
        const g = MaitAI.imageQuality.face(found.faces[0]);
        out.face = g;
        const parts = [
          'Face fills ' + (g.area * 100).toFixed(1) + '% of the frame',
          'tilted ' + Math.abs(g.roll) + '°',
          'turned ' + Math.abs(g.yaw) + '°',
        ];
        const notes = [];
        if (g.closeUp) {
          notes.push('close-up face — the shape of a selfie');
        }
        if (g.partial) {
          notes.push('face partly outside the frame');
        }
        stages.set(
          'geometry',
          notes.length ? 'warn' : 'done',
          parts.join(' · ') + (notes.length ? ' — ' + notes.join('; ') : '')
        );
      }
    }

    stages.set('quality', 'processing', '', 'Analysing image quality');
    const q = MaitAI.imageQuality.image(img);
    out.quality = q;
    stages.set(
      'quality',
      q.issues.length ? 'warn' : 'done',
      q.issues.length
        ? q.issues
            .map(function (i) {
              return i.text;
            })
            .join(' · ')
        : 'Brightness ' +
            q.brightness +
            ' · contrast ' +
            q.contrast +
            ' · sharpness ' +
            q.sharpness,
      'Evaluating the proof photo on the server'
    );

    const items = [];
    if (out.face) {
      items.push(['Face', (out.face.area * 100).toFixed(1) + '%']);
    }
    items.push(['Faces', String(out.faces)]);
    items.push(['Brightness', String(q.brightness)]);
    items.push(['Sharpness', String(q.sharpness)]);
    hud(items);
    return out;
  }

  function downscaled(blob) {
    if (blob.size <= MAX_UPLOAD) {
      return Promise.resolve(blob);
    }
    return createImageBitmap(blob).then(function (bitmap) {
      const scale = Math.min(1, UPLOAD_EDGE / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return new Promise(function (resolve) {
        canvas.toBlob(resolve, 'image/jpeg', 0.9);
      });
    });
  }

  function proofCheck(source, run) {
    stages.set('proof', 'processing', 'Checking on the server…');
    if (source.stored) {
      const row = source.stored;
      return Promise.resolve({
        status: 'fail',
        stored: true,
        is_selfie: row.is_selfie,
        missing: row.missing || [],
        explanation: row.explanation,
        message: row.message,
        outcome: row.outcome_label,
        // Flag mode: the photo was accepted and the AI went ahead; the office verifies it.
        accepted: row.outcome !== 'rejected',
      });
    }
    if (!navigator.onLine) {
      return Promise.resolve({
        status: 'unavailable',
        reason: 'This device is offline, so the server’s AI check could not run.',
      });
    }
    const started = Date.now();
    ticker = setInterval(function () {
      if (run === runId && stages.get('proof').state === 'processing') {
        stages.set(
          'proof',
          'processing',
          'Checking on the server… ' + Math.round((Date.now() - started) / 1000) + ' s'
        );
      }
    }, 1000);
    return downscaled(source.blob).then(function (upload) {
      const form = new FormData();
      form.append('photo', upload, 'photo.jpg');
      return new Promise(function (resolve) {
        api
          .request({
            path: '/admin/ai-verification/photo-check/',
            method: 'POST',
            body: form,
            ajax: { timeout: SERVER_TIMEOUT_MS },
          })
          .done(resolve)
          .fail(function (problem, status) {
            resolve({
              status: 'unavailable',
              reason:
                status === 'timeout'
                  ? 'The server took too long to answer.'
                  : (problem && problem.detail) || 'The server’s AI check could not be reached.',
            });
          });
      }).finally(function () {
        clearInterval(ticker);
        ticker = null;
      });
    });
  }

  function missingText(missing) {
    return (missing || [])
      .map(function (m) {
        return ITEMS[m] || m;
      })
      .join(', ');
  }

  function showResult(kind, html) {
    $d.attr('data-result', kind);
    el('result').prop('hidden', false).html(html);
  }

  function finish(verdict, local) {
    const notes = [];
    if (local && local.face && local.face.closeUp) {
      notes.push(
        'A close-up face fills ' +
          (local.face.area * 100).toFixed(1) +
          '% of the frame — the shape of a selfie.'
      );
    }
    if (local && local.faces > 1) {
      notes.push(local.faces + ' faces are visible in the photo.');
    }
    if (local && local.quality && local.quality.issues.length) {
      local.quality.issues.forEach(function (i) {
        notes.push(i.text + '.');
      });
    }
    notes.push('Liveness: not verified — a single still photo cannot prove it.');
    const notesHtml =
      '<ul class="aiscan__notes">' +
      notes
        .map(function (n) {
          return '<li>' + esc(n) + '</li>';
        })
        .join('') +
      '</ul>';

    if (verdict.status === 'pass') {
      stages.set('proof', 'done', 'All four in one frame', 'Verification complete');
      stages.set('complete', 'done', 'Verified by the server’s AI check');
      heading(
        'AI Verification Successful',
        'The photo shows the Mait, gloves, AI gun and animal together.'
      );
      renderer.setResult('success');
      showResult(
        'success',
        '<p class="aiscan__verdict">' +
          ICON +
          '<path d="M20 6 9 17l-5-5" /></svg>Proof photo accepted</p>' +
          (verdict.explanation
            ? '<p class="aiscan__why">' + esc(verdict.explanation) + '</p>'
            : '') +
          notesHtml
      );
    } else if (verdict.status === 'fail') {
      const what = verdict.is_selfie ? 'Selfie' : 'Missing: ' + missingText(verdict.missing);
      stages.set(
        'proof',
        'failed',
        what + (verdict.stored ? ' — recorded when the Mait uploaded it' : ''),
        'Verification complete'
      );
      let done = 'Fails the proof-photo rule';
      let sub = 'This photo does not meet the proof-photo rule.';
      if (verdict.stored && verdict.accepted) {
        done = 'Accepted — for the office to verify';
        sub = 'The AI was completed with this photo. Verify it in the evidence view.';
      } else if (verdict.stored) {
        done = 'Refused at upload';
        sub = 'This photo was refused on the Mait’s phone.';
      }
      stages.set('complete', 'done', done);
      heading(verdict.is_selfie ? 'Selfie Detected' : 'Incomplete Proof Photo', sub);
      renderer.setResult('fail');
      showResult(
        'fail',
        '<p class="aiscan__verdict">' +
          ICON +
          '<path d="M18 6 6 18M6 6l12 12" /></svg>' +
          esc(verdict.is_selfie ? 'A selfie, not a proof photo' : 'Not all four in one frame') +
          '</p>' +
          ((verdict.missing || []).length
            ? '<p class="aiscan__missing">' +
              verdict.missing
                .map(function (m) {
                  return (
                    '<span class="aiscan__chip">No ' +
                    esc((ITEMS[m] || m).toLowerCase()) +
                    '</span>'
                  );
                })
                .join('') +
              '</p>'
            : '') +
          (verdict.explanation
            ? '<p class="aiscan__why">' + esc(verdict.explanation) + '</p>'
            : '') +
          (verdict.message
            ? '<p class="aiscan__hindi" lang="hi"><span>Shown to the Mait</span>' +
              esc(verdict.message) +
              '</p>'
            : '') +
          notesHtml
      );
    } else {
      stages.set('proof', 'failed', verdict.reason || 'Not available', 'Not verified');
      stages.set('complete', 'failed', 'Not verified');
      heading('AI Check Unavailable', 'Not verified — the server’s AI check did not answer.');
      renderer.setResult('warn');
      showResult(
        'warn',
        '<p class="aiscan__verdict">' +
          ICON +
          '<path d="M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" /></svg>' +
          'Not verified</p>' +
          '<p class="aiscan__why">' +
          esc(verdict.reason || 'The AI check did not run.') +
          '</p>' +
          notesHtml
      );
      el('retry').prop('hidden', Boolean(session && session.stored));
    }
    el('retake').prop('hidden', !(session && session.blob));
  }

  async function retry() {
    if (!session || !session.blob) {
      return;
    }
    const run = runId;
    el('retry').prop('hidden', true);
    el('result').prop('hidden', true);
    $d.removeAttr('data-result');
    stages.set('complete', 'pending', '');
    heading('AI Facial Analysis in Progress', 'Retrying the server’s AI check');
    const verdict = await proofCheck(session, run);
    if (run === runId) {
      finish(verdict, session.local);
    }
  }

  function retake() {
    if (session && session.origin === 'camera') {
      startCamera();
    } else {
      el('file').val('').trigger('click');
    }
  }

  function close() {
    MaitAI.camera.stop();
    cleanupRun();
    session = null;
    if (dialog && dialog.open) {
      dialog.close();
    }
  }

  function bind() {
    el('close').on('click', close);
    dialog.addEventListener('close', function () {
      MaitAI.camera.stop();
      cleanupRun();
    });
    el('consent-ok').on('click', function () {
      sessionStorage.setItem(CONSENT_KEY, 'yes');
      const next = session && session.afterConsent;
      session = null;
      if (next) {
        next();
      }
    });
    el('consent-cancel').on('click', close);
    el('flip').on('click', function () {
      facing = facing === 'environment' ? 'user' : 'environment';
      startCamera();
    });
    el('choose').on('click', function () {
      el('file').val('').trigger('click');
    });
    el('shoot').on('click', function () {
      el('shoot').prop('disabled', true);
      MaitAI.camera
        .capture(el('video')[0])
        .then(function (blob) {
          analyse({ blob: blob, origin: 'camera' });
        })
        .catch(function (error) {
          el('camera-error').prop('hidden', false).text(error.message);
          el('shoot').prop('disabled', false);
        });
    });
    el('file').on('change', function () {
      chosen(this.files && this.files[0]);
    });
    el('retry').on('click', retry);
    el('retake').on('click', retake);
    el('full').on('click', function () {
      if (session && session.url && MaitAI.lightbox) {
        MaitAI.lightbox.open([{ src: session.url, alt: 'Proof photo', caption: '' }], 0);
      }
    });
    el('evidence').on('click', function () {
      const go = session && session.onEvidence;
      close();
      if (go) {
        go();
      }
    });
  }

  /** Replay the analysis on a photo that failed the selfie check (a `selfies/` row). */
  function openStored(row, options) {
    analyse({
      url: api.mediaUrl(row.photo_url),
      stored: row,
      onEvidence: options && options.onEvidence,
    });
  }

  MaitAI.aiScan = { openCamera: openCamera, openPicker: openPicker, openStored: openStored };
})(window.MaitAI, jQuery);
