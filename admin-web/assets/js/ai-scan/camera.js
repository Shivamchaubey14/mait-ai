/**
 * The camera: a live preview, a capture, and plain answers when the camera cannot be used.
 *
 * Browsers only open a camera on a secure page (https, or localhost). Where that is not the case,
 * or permission is refused, or there is no camera, `open` rejects with a message a person can
 * act on, and the scanner offers "Choose a photo" instead.
 */

(function (MaitAI) {
  'use strict';

  let stream = null;

  function supported() {
    return Boolean(
      window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia
    );
  }

  function explain(error) {
    const name = error && error.name;
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      return 'Camera permission was refused. Allow the camera for this site in the browser, or choose a photo instead.';
    }
    if (name === 'NotFoundError' || name === 'OverconstrainedError') {
      return 'No camera was found on this device. Choose a photo instead.';
    }
    if (name === 'NotReadableError') {
      return 'The camera is in use by another app. Close it and try again, or choose a photo.';
    }
    return 'The camera could not be opened. Choose a photo instead.';
  }

  function stop() {
    if (stream) {
      stream.getTracks().forEach(function (track) {
        track.stop();
      });
      stream = null;
    }
  }

  /** Start the preview in `video`. `facing` is 'environment' (rear) or 'user' (front). */
  async function open(video, facing) {
    if (!supported()) {
      throw new Error(
        window.isSecureContext
          ? 'This browser cannot use the camera. Choose a photo instead.'
          : 'The camera only works when the portal is opened over https. Choose a photo instead.'
      );
    }
    stop();
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: facing || 'environment' },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
        audio: false,
      });
    } catch (error) {
      throw new Error(explain(error));
    }
    video.srcObject = stream;
    await video.play();
  }

  /** Freeze the current frame as a JPEG blob, exactly as the camera saw it. */
  function capture(video) {
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    return new Promise(function (resolve, reject) {
      canvas.toBlob(
        function (blob) {
          if (blob) {
            resolve(blob);
          } else {
            reject(new Error('The photo could not be captured. Try again.'));
          }
        },
        'image/jpeg',
        0.92
      );
    });
  }

  MaitAI.camera = { supported: supported, open: open, capture: capture, stop: stop };
})(window.MaitAI);
