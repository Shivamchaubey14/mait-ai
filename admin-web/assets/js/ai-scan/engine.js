/**
 * The in-browser face engine: MediaPipe Face Landmarker, self-hosted under assets/vendor/mediapipe.
 *
 * Everything here runs on the admin's own machine. The photo is never sent anywhere by this file,
 * and nothing it computes (the 478 face points) is stored or sent: it exists to draw the mesh over
 * the face and to measure where the face is, then it is dropped with the page.
 *
 * Loaded once, lazily, on first use — the wasm and the model are ~19 MB, and most visits to the
 * verification page never open the scanner. A failed load is not cached, so "Retry" really
 * retries.
 */

(function (MaitAI) {
  'use strict';

  const BASE = 'assets/vendor/mediapipe/';
  const LOAD_TIMEOUT_MS = 30000;

  let loading = null;

  function url(path) {
    return new URL(BASE + path, document.baseURI).href;
  }

  function withTimeout(promise, ms, message) {
    return new Promise(function (resolve, reject) {
      const timer = setTimeout(function () {
        reject(new Error(message));
      }, ms);
      promise.then(
        function (value) {
          clearTimeout(timer);
          resolve(value);
        },
        function (error) {
          clearTimeout(timer);
          reject(error);
        }
      );
    });
  }

  async function create() {
    const vision = await import(url('vision_bundle.mjs'));
    const fileset = await vision.FilesetResolver.forVisionTasks(url('wasm'));
    const landmarker = await vision.FaceLandmarker.createFromOptions(fileset, {
      baseOptions: { modelAssetPath: url('face_landmarker.task'), delegate: 'CPU' },
      runningMode: 'IMAGE',
      // More than one, so a second face (a helper, a passer-by) is counted, not missed.
      numFaces: 5,
      minFaceDetectionConfidence: 0.5,
      minFacePresenceConfidence: 0.5,
    });
    return {
      landmarker: landmarker,
      tesselation: vision.FaceLandmarker.FACE_LANDMARKS_TESSELATION,
      oval: vision.FaceLandmarker.FACE_LANDMARKS_FACE_OVAL,
    };
  }

  /** Resolve with the ready engine; reject (and forget the attempt) on failure or timeout. */
  function load() {
    if (!loading) {
      loading = withTimeout(
        create(),
        LOAD_TIMEOUT_MS,
        'The AI vision engine took too long to load.'
      ).catch(function (error) {
        loading = null;
        throw error;
      });
    }
    return loading;
  }

  /**
   * Find faces in a decoded <img>. Resolves with `{faces, tesselation, oval}`; `faces` is one
   * array of normalised `{x, y, z}` landmarks per face, largest first.
   */
  async function detect(image) {
    const engine = await load();
    const result = engine.landmarker.detect(image);
    const faces = (result.faceLandmarks || []).slice().sort(function (a, b) {
      return spread(b) - spread(a);
    });
    return { faces: faces, tesselation: engine.tesselation, oval: engine.oval };
  }

  function spread(points) {
    let minX = 1;
    let maxX = 0;
    let minY = 1;
    let maxY = 0;
    points.forEach(function (p) {
      minX = Math.min(minX, p.x);
      maxX = Math.max(maxX, p.x);
      minY = Math.min(minY, p.y);
      maxY = Math.max(maxY, p.y);
    });
    return (maxX - minX) * (maxY - minY);
  }

  MaitAI.faceEngine = { load: load, detect: detect };
})(window.MaitAI);
