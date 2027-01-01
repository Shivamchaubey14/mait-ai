/**
 * API client for the admin portal (SRS §9).
 *
 * Thin wrapper over jQuery AJAX. Every request goes through here so authentication, token
 * refresh and error shaping exist in exactly one place — a `$.ajax` call sprinkled into a
 * page would miss all three.
 */

window.MaitAI = window.MaitAI || {};

(function (MaitAI, $) {
  'use strict';

  /**
   * Where the API lives.
   *
   * Deployed, nginx serves the portal and the API from one origin, so a relative path is
   * correct and avoids baking a hostname into the build. On the no-Docker development path
   * the portal is static-served on 9000 while Django runs on 8001 — a relative path there
   * asks the file server for `/api/v1` and gets a 404 that looks like a broken portal.
   *
   * Dev settings enable CORS for exactly this. Set `window.MAITAI_API_BASE` before this
   * script to point somewhere else.
   */
  const BASE_URL = (function () {
    if (window.MAITAI_API_BASE) {
      return window.MAITAI_API_BASE;
    }
    const port = window.location.port;
    // Only the two static file servers have the API somewhere else. start_dev.ps1 serves the
    // portal on 8080 beside Django on 8000; start-lan.ps1 on 9000 beside Django on 8001.
    // Everywhere else — Django serving the portal itself on 8000 or 8010, Caddy on 8001, nginx
    // on 80/443 — the page and the API share an origin. This used to send every port it did
    // not know to 8001, so the portal opened from Django on 8000 could not sign anybody in.
    if (port === '8080') {
      return window.location.protocol + '//' + window.location.hostname + ':8000/api/v1';
    }
    if (port === '9000') {
      return window.location.protocol + '//' + window.location.hostname + ':8001/api/v1';
    }
    return '/api/v1';
  })();

  const STORAGE_KEY = 'maitai.tokens';
  const PROFILE_KEY = 'maitai.profile';

  /* --- token storage ------------------------------------------------------------------
   * sessionStorage, not localStorage: back-office machines are shared, and a token that
   * survives closing the browser is a token someone else can use.
   */
  const tokens = {
    get() {
      try {
        return JSON.parse(sessionStorage.getItem(STORAGE_KEY)) || {};
      } catch (e) {
        return {};
      }
    },
    set(value) {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(value));
    },
    clear() {
      sessionStorage.removeItem(STORAGE_KEY);
      // The profile goes with them. It says which sections this account may open, and one
      // left behind would draw the last person's sidebar for the next person to sign in.
      sessionStorage.removeItem(PROFILE_KEY);
    },
  };

  /* --- who is signed in ----------------------------------------------------------------
   * The portal is one static file per screen, so without this every page would have to ask
   * the API who it is serving before it could draw its own sidebar — and would draw the
   * wrong one, or none, for as long as that took.
   *
   * A convenience and never a control. Each section's endpoints check access for themselves,
   * because a menu has nothing to say about a URL typed into the address bar.
   */
  const profile = {
    get() {
      try {
        return JSON.parse(sessionStorage.getItem(PROFILE_KEY));
      } catch (e) {
        return null;
      }
    },
    set(value) {
      if (!value) {
        return null;
      }
      // Only the parts a screen actually draws. The rest of `/auth/me/` is a Mait's scope,
      // which no portal screen reads.
      const kept = {
        id: value.id,
        username: value.username,
        full_name: value.full_name,
        role: value.role,
        role_display: value.role_display,
        portal_sections: value.portal_sections || [],
        // How much of the network this account sees. Cached with the rest of the profile
        // because every screen that narrows itself draws the same line saying so, and one
        // that had to ask separately is one that can forget to.
        zones: value.zones || { scoped: false, names: [] },
      };
      sessionStorage.setItem(PROFILE_KEY, JSON.stringify(kept));
      return kept;
    },
    clear() {
      sessionStorage.removeItem(PROFILE_KEY);
    },
  };

  /* --- errors -------------------------------------------------------------------------
   * The API speaks RFC 7807 (SRS §9.11). Normalise once so callers never parse jqXHR.
   */
  function toProblem(jqXHR) {
    const fallback = {
      type: 'about:blank',
      title: 'Request failed',
      status: jqXHR.status || 0,
      detail:
        jqXHR.status === 0
          ? 'Could not reach the server. Check your connection.'
          : 'Something went wrong. Please try again.',
      errors: {},
    };
    try {
      return Object.assign(fallback, JSON.parse(jqXHR.responseText));
    } catch (e) {
      return fallback;
    }
  }

  /** Flatten field errors into lines suitable for a form summary. */
  function problemToLines(problem) {
    const lines = [];
    Object.keys(problem.errors || {}).forEach(function (field) {
      (problem.errors[field] || []).forEach(function (message) {
        lines.push(field === 'non_field_errors' ? message : field + ': ' + message);
      });
    });
    return lines.length ? lines : [problem.detail];
  }

  /* --- transport ---------------------------------------------------------------------- */

  let refreshInFlight = null;

  function refreshAccessToken() {
    // Deduplicated: a dashboard fires several requests at once, and without this every one
    // of them would kick off its own refresh and invalidate the others' new token.
    if (refreshInFlight) {
      return refreshInFlight;
    }
    const stored = tokens.get();
    if (!stored.refresh) {
      return $.Deferred().reject().promise();
    }

    refreshInFlight = $.ajax({
      url: BASE_URL + '/auth/refresh/',
      method: 'POST',
      contentType: 'application/json',
      // This call does not go through `request`, so it needs the tunnel header of its own —
      // see `settings.beforeSend` below. Without it a session behind ngrok survives exactly
      // one access token and then bounces the operator to login every fifteen minutes.
      headers: { 'ngrok-skip-browser-warning': 'true' },
      data: JSON.stringify({ refresh: stored.refresh }),
    })
      .done(function (data) {
        tokens.set({ access: data.access, refresh: data.refresh || stored.refresh });
      })
      .always(function () {
        refreshInFlight = null;
      });

    return refreshInFlight;
  }

  function request(options) {
    const settings = $.extend(
      {
        url: BASE_URL + options.path,
        method: options.method || 'GET',
        dataType: 'json',
      },
      options.ajax || {}
    );

    if (options.body !== undefined && !(options.body instanceof FormData)) {
      settings.contentType = 'application/json';
      settings.data = JSON.stringify(options.body);
    } else if (options.body instanceof FormData) {
      settings.contentType = false;
      settings.processData = false;
      settings.data = options.body;
    }

    if (options.query) {
      settings.url += '?' + $.param(options.query);
    }

    settings.beforeSend = function (xhr) {
      const access = tokens.get().access;
      if (access) {
        xhr.setRequestHeader('Authorization', 'Bearer ' + access);
      }
      // Harmless everywhere, and the difference between working and not when the portal is
      // reached through an ngrok tunnel — which is how somebody off this network opens it.
      // Without it ngrok's free tier answers anything browser-shaped with an HTML
      // interstitial, which arrives here as a JSON parse failure and reads, on every screen
      // at once, as the server being down. mobile/src/api/client.ts carries the same header
      // for the same reason.
      xhr.setRequestHeader('ngrok-skip-browser-warning', 'true');
    };

    return $.ajax(settings).catch(function (jqXHR) {
      // Access tokens last ~15 minutes (SRS §16), so expiry mid-session is routine.
      // Retry once; a second failure means the refresh token is gone too.
      if (jqXHR.status === 401 && !options._retried) {
        return refreshAccessToken().then(
          function () {
            return request($.extend({}, options, { _retried: true }));
          },
          function () {
            tokens.clear();
            // Relative, so the portal works when it is not served from the domain root.
            window.location.href = 'login.html';
            return $.Deferred().reject(toProblem(jqXHR)).promise();
          }
        );
      }
      return $.Deferred().reject(toProblem(jqXHR)).promise();
    });
  }

  /**
   * ajax options for sending a file, reporting the transfer as it goes.
   *
   * Shared by every upload rather than written out per endpoint: the seconds a 28 MB workbook
   * spends on an office line are seconds the operator is looking at a card that says nothing,
   * and one of the two upload calls having a progress hook was simply an oversight.
   */
  function sending(onProgress) {
    return {
      xhr: function () {
        const xhr = new window.XMLHttpRequest();
        if (typeof onProgress === 'function') {
          xhr.upload.addEventListener('progress', function (event) {
            if (event.lengthComputable) {
              onProgress(Math.round((event.loaded / event.total) * 100));
            }
          });
        }
        return xhr;
      },
      timeout: 0, // a 28 MB upload on a slow office line must not be cut off
    };
  }

  /**
   * Read a response body through, reporting how far along it is.
   *
   * `response.blob()` resolves once, at the end, which is a spinner however it is drawn. The
   * body is a stream, so it can be read chunk by chunk and measured against `Content-Length`.
   *
   * Falls back to `blob()` untouched wherever the browser has no readable stream or the
   * server sent no length. The caller is told the length is unknown rather than handed a
   * made-up fraction: "unknown" is a state a bar can draw honestly and a wrong number is not.
   */
  function measured(response, onProgress) {
    const total = Number(response.headers.get('Content-Length'));
    if (!response.body || !response.body.getReader || !total) {
      onProgress({ phase: 'receiving', fraction: null });
      return response.blob();
    }

    const reader = response.body.getReader();
    const chunks = [];
    let received = 0;

    const pump = function () {
      return reader.read().then(function (result) {
        if (result.done) {
          return new Blob(chunks, { type: response.headers.get('Content-Type') || '' });
        }
        chunks.push(result.value);
        received += result.value.length;
        // Clamped: a gzipped response reports the compressed length in the header and the
        // decompressed length through the reader, which otherwise walks the bar past 100%.
        onProgress({ phase: 'receiving', fraction: Math.min(1, received / total) });
        return pump();
      });
    };

    onProgress({ phase: 'receiving', fraction: 0 });
    return pump();
  }

  /* --- breed names, cached -------------------------------------------------------------
   * Straws, indents, AI events and the oversight table all store a breed by its CODE. The
   * code is an identity key, not a label: for a sexed breed it can read "GAUSORT SEMEN
   * SAHIWAL" where the breed's name is "SAHIWAL SEX SORTED SEMEN", so a screen that prints
   * the code shows a Mait the wrong thing. Every screen that shows a breed resolves the code
   * to its name through here, falling back to the code — which is never wrong, only ugly.
   *
   * Fetched once and cached for the life of the page: the list is small and never changes
   * under a screen. A page warms the cache with `loadBreedNames()` before its first render
   * and then reads names synchronously with `breedName(code)`.
   */
  let breedNamePromise = null;
  const breedNameByCode = {};

  function loadBreedNames() {
    if (!breedNamePromise) {
      breedNamePromise = request({ path: '/admin/breeds/' }).then(function (data) {
        const list = (data && (data.results || data)) || [];
        list.forEach(function (breed) {
          if (breed && breed.code) {
            breedNameByCode[breed.code] = breed.name || breed.code;
          }
        });
        return breedNameByCode;
      });
    }
    return breedNamePromise;
  }

  function breedName(code) {
    if (!code) {
      return code;
    }
    return breedNameByCode[code] || code;
  }

  /* --- public surface ------------------------------------------------------------------
   * Mirrors docs/API_CONTRACT.md. Keep it in step — the contract is frozen, and a client
   * that drifts from it fails in production rather than in review.
   */
  MaitAI.api = {
    loadBreedNames: loadBreedNames,
    breedName: breedName,
    tokens: tokens,
    profile: profile,
    problemToLines: problemToLines,

    /** Exposed for the callers that stream a file and cannot go through request(). */
    baseUrl: function () {
      return BASE_URL;
    },

    /**
     * Fetch an export and hand it to the browser as a file.
     *
     * Not a plain link. These endpoints stream and they need the bearer token, and an
     * `<a href>` arrives unauthenticated — which bounces the operator to the login screen
     * with no explanation and no file. So the blob is fetched, wrapped in an object URL and
     * clicked programmatically.
     *
     * Lives here rather than on a screen because two screens export now, and a download that
     * forgets its `Authorization` header on one of them is a bug nobody sees until an admin
     * needs the file.
     *
     * Returns a promise that rejects on a non-2xx, so the caller owns the wording of the
     * failure — "try a narrower date range" is true of one export and not of the other.
     *
     * `onProgress` is optional and receives `{ phase, fraction }`:
     *
     *   `preparing`  the request is out and nothing has come back. On these endpoints that is
     *                where most of the wait lives — an xlsx is a zip and cannot be valid until
     *                its central directory is written, so the server has to finish building
     *                before it can send a byte. Reported as its own phase because a bar sitting
     *                at 0% for four seconds and then filling looks broken, and it is not.
     *   `receiving`  bytes arriving. `fraction` is 0–1, or `null` where no `Content-Length`
     *                came back — a streamed export cannot send one, it has not finished
     *                counting. Guessing a total and then revising it is what makes a bar run
     *                to the end and jump back.
     *   `done`       the file is in hand.
     */
    download: function (path, filename, onProgress) {
      if (onProgress) {
        onProgress({ phase: 'preparing', fraction: null });
      }
      return fetch(BASE_URL + path, {
        headers: {
          Authorization: 'Bearer ' + tokens.get().access,
          // fetch, not $.ajax, so the tunnel header is repeated here — an export that came
          // back as ngrok's interstitial would save a page of HTML named report.csv.
          'ngrok-skip-browser-warning': 'true',
        },
      })
        .then(function (response) {
          if (!response.ok) {
            throw new Error('export failed: ' + response.status);
          }
          return onProgress ? measured(response, onProgress) : response.blob();
        })
        .then(function (blob) {
          const link = document.createElement('a');
          link.href = URL.createObjectURL(blob);
          link.download = filename;
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          URL.revokeObjectURL(link.href);
          if (onProgress) {
            onProgress({ phase: 'done', fraction: 1 });
          }
        });
    },

    /**
     * POST a multipart form and get back both a file (blob) AND a JSON summary the server put in
     * a response header. One call gives a page the figures to render and the file to offer for
     * download, with no second upload. `fetch`, not the shared `request`, because jQuery AJAX
     * cannot read a custom response header off a blob.
     *
     * Access tokens last ~15 minutes and an operator can sit on an upload page far longer than
     * that, so a 401 is refreshed and the upload retried once — exactly as `request` does — rather
     * than surfaced as "authentication required". Shared by the SUGAM Compiler and the SAP Sale
     * Generator. Resolves to `{ summary, blob, filename }`; rejects with a `{ detail }` problem.
     */
    uploadForFile: function (path, formData, summaryHeader, fallbackName) {
      function send(retried) {
        return fetch(BASE_URL + path, {
          method: 'POST',
          headers: {
            Authorization: 'Bearer ' + (tokens.get().access || ''),
            'ngrok-skip-browser-warning': 'true',
          },
          body: formData,
        }).then(function (response) {
          if (response.status === 401 && !retried) {
            return Promise.resolve(refreshAccessToken()).then(
              function () {
                return send(true);
              },
              function () {
                tokens.clear();
                window.location.href = 'login.html';
                throw { detail: 'Your session has expired. Please sign in again.' };
              }
            );
          }
          if (!response.ok) {
            return response.json().then(
              function (problem) {
                throw problem && problem.detail ? problem : { detail: 'That did not work.' };
              },
              function () {
                throw { detail: 'Request failed (' + response.status + ').' };
              }
            );
          }
          const header = response.headers.get(summaryHeader);
          let summary = null;
          if (header) {
            try {
              summary = JSON.parse(decodeURIComponent(header));
            } catch (e) {
              summary = null;
            }
          }
          const disposition = response.headers.get('Content-Disposition') || '';
          const match = /filename="?([^"]+)"?/.exec(disposition);
          const filename = match ? match[1] : fallbackName;
          return response.blob().then(function (blob) {
            return { summary: summary, blob: blob, filename: filename };
          });
        });
      }
      return send(false);
    },

    /** Compile a SUGAM demand against the rate master and each member's milk money. */
    compileSugam: function (formData) {
      return this.uploadForFile(
        '/admin/sugam/compile/',
        formData,
        'X-Sugam-Summary',
        'SUGAM_Compiled.xlsx'
      );
    },

    /** Generate the SAP sales-order files (Cattle Feed / Ghee / AI) from a SUGAM demand. */
    generateSapOrder: function (formData) {
      return this.uploadForFile(
        '/admin/sap-order/generate/',
        formData,
        'X-Sap-Summary',
        'SAP_Orders.zip'
      );
    },

    /** The member master the generator reuses when none is uploaded (latest from SAP upload). */
    sapMemberMaster: function () {
      return request({ path: '/admin/sap-order/member-master/' });
    },

    // --- SAP Sale Generator config: the product -> material mappings and the category files ---
    sapMappings: function () {
      return request({ path: '/admin/sap-order/mappings/' });
    },
    createSapMapping: function (body) {
      return request({ path: '/admin/sap-order/mappings/', method: 'POST', body: body });
    },
    updateSapMapping: function (id, body) {
      return request({
        path: '/admin/sap-order/mappings/' + id + '/',
        method: 'PATCH',
        body: body,
      });
    },
    deleteSapMapping: function (id) {
      return request({ path: '/admin/sap-order/mappings/' + id + '/', method: 'DELETE' });
    },
    sapCategories: function () {
      return request({ path: '/admin/sap-order/categories/' });
    },
    updateSapCategory: function (id, body) {
      return request({
        path: '/admin/sap-order/categories/' + id + '/',
        method: 'PATCH',
        body: body,
      });
    },

    /**
     * Resolve a media path the API returned into a URL the browser can actually fetch.
     *
     * `ai_photo_url` comes back root-relative — `/media/ai-photos/…` — which is correct
     * behind nginx, where the portal and the API share an origin. On the no-Docker
     * development path the portal is static-served on 8080, so the browser asked the file
     * server for the photo and got a 404: the proof photo, the one thing the event detail
     * screen exists to show, rendered as a broken-image glyph on a dark box.
     *
     * Absolute URLs pass through untouched — in production the photos are signed S3 links,
     * and prefixing one with an origin would break it.
     */
    mediaUrl: function (path) {
      if (!path) {
        return '';
      }
      if (/^(https?:)?\/\//i.test(path)) {
        return path;
      }
      return MaitAI.api.serverUrl(path);
    },

    /**
     * Resolve a path on the server the API is on, whatever origin that turns out to be.
     *
     * Not everything the portal links to is under `/api/v1` — Django's own admin is at
     * `/admin/` on that same host. A plain `href="/admin/"` is right behind nginx and wrong
     * on the development path, where the portal is static-served on 8080 and the browser
     * would ask the file server for a page Django is holding on 8000.
     */
    serverUrl: function (path) {
      const origin = BASE_URL.replace(/\/api\/v1\/?$/, '');
      return origin + (String(path || '').charAt(0) === '/' ? '' : '/') + (path || '');
    },

    login: function (username, password) {
      return request({
        path: '/auth/login/',
        method: 'POST',
        body: { username: username, password: password },
      }).then(function (data) {
        tokens.set({ access: data.access, refresh: data.refresh });
        return data;
      });
    },

    /**
     * Ask for a password-reset OTP by username (W1a).
     *
     * The code is sent to the number already on the account, never one the caller gives. The
     * server answers the same way whether or not the account exists, so this resolves on a
     * username that was never real — the page must not read the response as proof it was.
     */
    requestPasswordReset: function (username) {
      return request({
        path: '/auth/password/reset/request/',
        method: 'POST',
        body: { username: username },
      });
    },

    /** Verify the reset OTP and set the new password. Rejects on a wrong or expired code. */
    resetPassword: function (username, otp, newPassword) {
      return request({
        path: '/auth/password/reset/verify/',
        method: 'POST',
        body: { username: username, otp: otp, new_password: newPassword },
      });
    },

    logout: function () {
      const stored = tokens.get();
      return request({
        path: '/auth/logout/',
        method: 'POST',
        body: { refresh: stored.refresh },
      }).always(function () {
        tokens.clear();
      });
    },

    /** The signed-in account, including the portal sections it may open. */
    me: function () {
      return request({ path: '/auth/me/' }).then(function (data) {
        profile.set(data);
        return data;
      });
    },

    /** Every section an account can be given — what the access editor lists. */
    portalSections: function () {
      return request({ path: '/admin/users/portal-sections/' });
    },

    /**
     * Upload a SAP master file.
     *
     * Returns as soon as the job is queued — the Member Master is 100k+ rows and is parsed
     * asynchronously (SRS §6.1.6). Poll `uploadStatus` for progress rather than waiting.
     */
    uploadMaster: function (type, file, onProgress) {
      const form = new FormData();
      form.append('file', file);
      return request({
        path: '/admin/uploads/' + type + '/',
        method: 'POST',
        body: form,
        ajax: sending(onProgress),
      });
    },

    uploadStatus: function (id) {
      return request({ path: '/admin/uploads/' + id + '/' });
    },

    uploadHistory: function (query) {
      return request({ path: '/admin/uploads/', query: query });
    },

    dashboardSummary: function () {
      return request({ path: '/dashboard/summary/' });
    },

    // The unsettled-AI panel, loaded on its own so the summary tiles render without waiting on
    // its seconds-long computation. Cached server-side, so it is quick after the first read.
    dashboardCarryForward: function () {
      return request({ path: '/dashboard/carry-forward/' });
    },

    dashboardTrends: function (query) {
      return request({ path: '/dashboard/trends/', query: query });
    },

    // GPS of each completed insemination, for the Uttar Pradesh map below the trend chart. The
    // browser shades the districts from these points and overlays them as the "belt" layer.
    aiGeo: function (query) {
      return request({ path: '/dashboard/ai-geo/', query: query });
    },

    maitPerformance: function (query) {
      return request({ path: '/dashboard/mait-performance/', query: query });
    },

    mppCoverage: function (query) {
      return request({ path: '/dashboard/mpp-coverage/', query: query });
    },

    uploadErrors: function (id, query) {
      return request({ path: '/admin/uploads/' + id + '/errors/', query: query });
    },

    aiEvents: function (query) {
      return request({ path: '/ai-events/', query: query });
    },

    /**
     * The AI service requests the CRM desk has raised (SRS §6.3). A back-office account sees
     * every one; the server filters by `status`, `mpp_code`, `mait`, `member_code` when asked.
     * Read-only here — the desk raises them, the Maits act on them in the field app.
     */
    serviceRequests: function (query) {
      return request({ path: '/service-requests/', query: query });
    },

    serviceRequest: function (id) {
      return request({ path: '/service-requests/' + id + '/' });
    },

    aiEvent: function (id) {
      return request({ path: '/ai-events/' + id + '/' });
    },

    /** The step-by-step trail a dispute is settled from (SRS §9.6). */
    aiEventTimeline: function (id) {
      return request({ path: '/ai-events/' + id + '/timeline/' });
    },

    /** Delete one event (admin only). Takes the payment and attached records with it. */
    deleteAiEvent: function (id) {
      return request({ path: '/ai-events/' + id + '/', method: 'DELETE' });
    },

    /** Delete several events in one transaction (admin only). */
    bulkDeleteAiEvents: function (ids) {
      return request({ path: '/ai-events/bulk-delete/', method: 'POST', body: { ids: ids } });
    },

    /**
     * Complete a stuck member capture from the office (admin only).
     *
     * The office's one door into completion — the Mait's own is barred to an admin. Only a
     * member event at photo_captured / payment_pending whose deduction is already verified;
     * the server refuses anything else.
     */
    officeCompleteAiEvent: function (id) {
      return request({ path: '/ai-events/' + id + '/office-complete/', method: 'POST' });
    },

    /**
     * Complete a member capture WITHOUT its proof photo — the deliberate no-proof close.
     *
     * For a capture stuck at straw_verified whose photo never reached the server and never
     * will. Records the verified deduction and deducts the straw exactly as the ordinary close,
     * but attaches no photo, so the record carries no evidence. The server marks it so.
     */
    forceCompleteAiEvent: function (id) {
      return request({ path: '/ai-events/' + id + '/force-complete/', method: 'POST' });
    },

    /**
     * Upload the proof photo an unfinished capture never got — the office supplying the
     * evidence instead of waiving it.
     *
     * Only for an unfinished event with no photo on file; a straw_verified capture steps to
     * photo_captured and can then be completed as usual. The server keeps the Mait's recorded
     * time, sets no GPS pin, and never replaces a photo already on file.
     */
    uploadOfficeAiEventPhoto: function (id, file) {
      const form = new FormData();
      form.append('photo', file);
      return request({
        path: '/ai-events/' + id + '/office-photo/',
        method: 'POST',
        body: form,
      });
    },

    /**
     * Maits from SAP who have no mobile number and so cannot sign in.
     *
     * 93% of the roster arrives in this state, which is why activation is a screen of its
     * own rather than a field on a user form (docs/DATA_FINDINGS.md).
     */
    pendingMaits: function (query) {
      return request({ path: '/admin/users/pending-maits/', query: query });
    },

    activateMait: function (body) {
      return request({ path: '/admin/users/activate-mait/', method: 'POST', body: body });
    },

    /** The whole Sahayak roster, activated or not — see the endpoint's own docstring. */
    maitRoster: function (query) {
      return request({ path: '/admin/users/maits/', query: query });
    },

    /**
     * The roster with each Mait's mapped MPPs, as an xlsx, narrowed by the same filters as
     * `maitRoster` (paging is ignored: the file is the whole filtered roster).
     */
    maitRosterExport: function (query) {
      const search = $.param(query || {});
      return MaitAI.api.download(
        '/admin/users/maits-export/' + (search ? '?' + search : ''),
        'maits-with-mpps-' + new Date().toISOString().slice(0, 10) + '.xlsx'
      );
    },

    /**
     * Correct one Mait's number or coverage.
     *
     * `mpp_codes` is the complete set they cover, not an addition — MPPs left out of it are
     * unassigned, which is what moves their members to somebody else.
     */
    updateMait: function (vendorCode, body) {
      return request({
        path: '/admin/users/maits/' + encodeURIComponent(vendorCode) + '/',
        method: 'PATCH',
        body: body,
      });
    },

    /**
     * The Mait ↔ MPP assignment sheet, edited and sent back.
     *
     * Runs the same import pipeline as the SAP masters: accepted, queued, polled through
     * `uploadStatus`, with rejected rows available from `uploadErrors`.
     */
    uploadAssignments: function (file, onProgress) {
      const form = new FormData();
      form.append('file', file);
      return request({
        path: '/admin/uploads/assignments/',
        method: 'POST',
        body: form,
        ajax: sending(onProgress),
      });
    },

    /** Stock across every Mait. The mait/ endpoints only ever report the caller's own. */
    /**
     * Stock with every Mait in reach, and on every store's shelf. Narrowed to the account's
     * own zones by the server; `{zone: id}` narrows it further for head office.
     */
    inventoryOversight: function (query) {
      return request({ path: '/admin/inventory/', query: query });
    },

    /**
     * One Mait's stock, in the same breakdown they see in the app.
     *
     * The oversight list carries straw counts only, because that is what decides whether
     * someone can work. This is the rest of the answer.
     */
    maitInventory: function (maitId) {
      return request({ path: '/admin/inventory/' + maitId + '/' });
    },

    /**
     * Credit stock straight to a Mait from the office — a manual adjustment, not an indent.
     *
     * Straws by `breed`, everything else by `product_ref_id` from the catalogue the detail
     * endpoint returns. Only ever adds. Answers with the Mait's stock as it now stands, in the
     * same shape `maitInventory` returns, so the holding panel can redraw from the response.
     */
    creditMaitStock: function (maitId, body) {
      return request({ path: '/admin/inventory/' + maitId + '/', method: 'POST', body: body });
    },

    /**
     * Pregnancy diagnosis rolled up per Mait.
     *
     * `/admin/pregnancy/`, not the `/pregnancy-checks/` the app uses: that one scopes itself
     * to the caller's own `mait_profile`, and an admin has none — so it answers an empty list
     * rather than a 403, which is the worst of both. A screen that looks like it loaded and
     * says nobody owes a check.
     */
    pregnancyOversight: function () {
      return request({ path: '/admin/pregnancy/' });
    },

    /**
     * One Mait's checks, in the same shape the app shows them.
     *
     * `window` is `due` (open, oldest first), `done` or `all`. Oldest first rather than the
     * app's soonest-first: this screen is read to find what has been dropped, and soonest
     * puts exactly that at the bottom.
     */
    maitPregnancyChecks: function (maitId, query) {
      return request({ path: '/admin/pregnancy/' + maitId + '/', query: query });
    },

    indents: function (query) {
      return request({ path: '/indents/', query: query });
    },

    /**
     * The detail behind the Exceptions card's Failed OTPs queue.
     *
     * `days` defaults to 1 on the API, matching the card. `outcome` narrows to one of
     * `attempts_exhausted` / `never_attempted` / `expired` / `superseded` / `open`, and the
     * last two of those only exist among codes nobody typed into — pass
     * `include_unattempted` with them or the answer is empty.
     */
    otpFailures: function (query) {
      return request({ path: '/admin/otp-failures/', query: query });
    },

    /**
     * The OTP pipeline: every code read back through made → gateway accepted → typed in →
     * used, the Super OTP asks beside them with a verdict on each (for information only),
     * and the funnel and gateway figures. `days` is 1, 7 or 30; `purpose`, `stage`,
     * `verdict` and `search` narrow it.
     */
    otpPipeline: function (query) {
      return request({ path: '/admin/otp-pipeline/', query: query });
    },

    /**
     * The audit trail, newest first.
     *
     * Every row arrives with a one-line `summary` already built — "Completed AI event 64" —
     * plus `changes` where the call site recorded a before/after and `facts` for the rest of
     * the metadata. `facets` says which actions and record types the filtered trail actually
     * holds, so the screen's filters are built from the data rather than from a list here.
     *
     * Read-only. There is no write path to the trail outside `record_audit` on the server.
     */
    auditTrail: function (query) {
      return request({ path: '/admin/audit/', query: query });
    },

    /**
     * The trail as a workbook, narrowed by the same filters the screen is showing.
     *
     * Goes through `download` rather than `request` for the reason every export here does:
     * it streams a file and it needs the bearer token. What is different about this one is
     * that fetching it *writes to the thing being fetched* — taking the trail away is itself
     * a personal-data read, and the server records it as one before it builds the file.
     */
    auditTrailExport: function (query, onProgress) {
      const search = $.param(query || {});
      // `MaitAI.api.download`, not a bare `download`: these are properties of one object
      // literal, not functions in this closure's scope.
      return MaitAI.api.download(
        '/admin/audit/export/' + (search ? '?' + search : ''),
        'audit-trail-' + new Date().toISOString().slice(0, 10) + '.xlsx',
        onProgress
      );
    },

    /**
     * The whole database as a backup ZIP (Super Admin only).
     *
     * Goes through `download` for the reason every export here does — it streams a file and
     * needs the bearer token, which an `<a href>` cannot carry. The server records the taking
     * of it in the audit trail before it builds the archive, so a download that never finishes
     * is still accounted for. `onProgress` receives the same `{ phase, fraction }` the other
     * exports report, so the sidebar card can show the wait honestly.
     */
    databaseBackup: function (onProgress) {
      const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '-');
      return MaitAI.api.download('/admin/backup/', 'maitai-backup-' + stamp + '.zip', onProgress);
    },

    /**
     * The detail behind one Exceptions card.
     *
     * `queue` is `pending-payments`, `low-stock`, `stale-indents`, `overdue-checks` or
     * `declined-checks`. Failed OTPs has its own endpoint — see `otpFailures` — because
     * deciding *why* a code failed needs more than a row builder; both answer in the same
     * row shape, so one dialog reads either.
     */
    exceptionQueue: function (queue, query) {
      return request({ path: '/admin/exceptions/' + queue + '/', query: query });
    },

    /**
     * A month's Mait payout, as the screen previews it.
     *
     * `month` is `YYYY-MM` and may be omitted, which answers for the month just gone — this
     * report is run to pay people for a month that has finished.
     *
     * Account numbers and PANs come back masked. The workbook behind `Download` carries them
     * whole, because it is a payment instruction and a masked account cannot be paid into.
     */
    maitPayment: function (query) {
      return request({ path: '/reports/mait-payment/', query: query });
    },

    /** The commission, retainer and straw rate the payout is computed from. */
    payoutScheme: function () {
      return request({ path: '/reports/mait-payment/scheme/' });
    },

    /** Months whose Finance payment has been recorded: the Payment Summary list. */
    paymentSummaries: function () {
      return request({ path: '/reports/mait-payment/summary/' });
    },

    paymentSummary: function (month) {
      return request({ path: '/reports/mait-payment/summary/' + encodeURIComponent(month) + '/' });
    },

    /**
     * Record Finance's payment for a finished month from its payment sheet. The first upload
     * freezes the month; a later one replaces only the paid amounts.
     */
    recordPaymentSummary: function (month, file, financeAiCount, onProgress) {
      const form = new FormData();
      form.append('month', month);
      form.append('file', file);
      form.append('finance_ai_count', financeAiCount || '');
      return request({
        path: '/reports/mait-payment/summary/',
        method: 'POST',
        body: form,
        ajax: sending(onProgress),
      });
    },

    savePayoutScheme: function (body) {
      return request({ path: '/reports/mait-payment/scheme/', method: 'PATCH', body: body });
    },

    /**
     * Upload Finance's "settled from MAIT payment" sheet — the Unsettled AI export with the
     * balances Finance recovered from the MAITs. The members on it drop off the Unsettled list.
     * Re-uploading a sheet of the same filename replaces it rather than doubling the credit.
     * Resolves to `{ rows, matched, unmatched: [codes], total }`.
     */
    uploadSettledFromMait: function (file, onProgress) {
      const form = new FormData();
      form.append('file', file);
      return request({
        path: '/reports/unsettled/settlements/',
        method: 'POST',
        body: form,
        ajax: sending(onProgress),
      });
    },

    /** What has been settled from the MAITs' payment: the running total and the uploaded sheets. */
    settledFromMait: function () {
      return request({ path: '/reports/unsettled/settlements/' });
    },

    /**
     * The catalogue a Mait can ask for, straws aside.
     *
     * It is what names an indent: a request raised against a product that is not here reads
     * as "25 × Consumable" on every screen, which tells a depot nothing about what to pack.
     */
    products: function (query) {
      return request({ path: '/admin/products/', query: query });
    },

    createProduct: function (body) {
      return request({ path: '/admin/products/', method: 'POST', body: body });
    },

    updateProduct: function (id, body) {
      return request({ path: '/admin/products/' + id + '/', method: 'PATCH', body: body });
    },

    deleteProduct: function (id) {
      return request({ path: '/admin/products/' + id + '/', method: 'DELETE' });
    },

    /**
     * The semen list — the breeds a Mait can be issued and can ask for.
     *
     * Straws themselves are never typed in: they arrive by being issued against an indent,
     * by number or as a bundle of one of these breeds. This is the list behind that.
     */
    breeds: function (query) {
      return request({ path: '/admin/breeds/', query: query });
    },

    createBreed: function (body) {
      return request({ path: '/admin/breeds/', method: 'POST', body: body });
    },

    updateBreed: function (id, body) {
      return request({ path: '/admin/breeds/' + id + '/', method: 'PATCH', body: body });
    },

    deleteBreed: function (id) {
      return request({ path: '/admin/breeds/' + id + '/', method: 'DELETE' });
    },

    /**
     * Which masters have a landed upload behind them, and what it was.
     *
     * Asked rather than worked out from the upload history, because "landed" means a
     * particular set of statuses and a portal that guessed wrong would offer a download of a
     * file that never became the master.
     */
    uploadSnapshots: function () {
      return request({ path: '/admin/uploads/snapshots/' });
    },

    /**
     * How far a master download has got, by the token it was started with.
     *
     * Rows copied, out of rows to copy. It is the only honest measure of that wait: an xlsx
     * cannot be sent until it is finished, so until then the transfer has nothing to report
     * and the browser sees a flat zero.
     */
    uploadSnapshotProgress: function (token) {
      return request({
        path: '/admin/uploads/snapshots-progress/',
        query: { token: token },
      });
    },

    // One row, not a collection — a pregnancy diagnosis is the same work whatever the animal,
    // so it is priced once rather than eighteen times like the breeds above.
    pregnancyRate: function () {
      return request({ path: '/admin/pregnancy/rate/' });
    },

    updatePregnancyRate: function (body) {
      return request({ path: '/admin/pregnancy/rate/', method: 'PATCH', body: body });
    },

    approveIndent: function (id) {
      return request({ path: '/indents/' + id + '/approve/', method: 'POST', body: {} });
    },

    rejectIndent: function (id, reason) {
      return request({
        path: '/indents/' + id + '/reject/',
        method: 'POST',
        body: { reason: reason || '' },
      });
    },

    /**
     * Record a handover.
     *
     * Straw indents pass `straw_numbers` — the number printed on each straw — and never a
     * count: the app scans a number against the Mait's stock, so a quantity with nothing
     * behind it credits a balance that cannot be scanned. Consumables pass `qty`.
     */
    issueIndent: function (id, body) {
      return request({ path: '/indents/' + id + '/issue/', method: 'POST', body: body });
    },

    activationReadiness: function () {
      return request({ path: '/dashboard/activation-readiness/' });
    },

    createUser: function (body) {
      return request({ path: '/admin/users/', method: 'POST', body: body });
    },

    updateUser: function (id, body) {
      return request({ path: '/admin/users/' + id + '/', method: 'PATCH', body: body });
    },

    mpps: function (query) {
      return request({ path: '/mpp/', query: query });
    },

    /** Every plant with its name and MPP count — the directory's own filter list. */
    plants: function () {
      return request({ path: '/mpp/plants/' });
    },

    members: function (query) {
      return request({ path: '/members/', query: query });
    },

    /** One member, with her full card and the animals already registered to her. */
    member: function (memberCode) {
      return request({ path: '/members/' + encodeURIComponent(memberCode) + '/' });
    },

    /** Every member code she has had (joined on the SAP vendor), and the AI under each. */
    memberHistory: function (memberCode) {
      return request({ path: '/members/' + encodeURIComponent(memberCode) + '/history/' });
    },

    /**
     * Her milk procurement as clean decadal cycles (1st–10th, 11th–20th, 21st–end), newest first.
     *
     * The raw rows are SAP's overlapping cumulative snapshots; the server groups and
     * de-duplicates them into cycles, marks the current open one, and carries the AI drawn
     * against each cycle's milk. What the milk-history screen reads.
     */
    memberProcurement: function (memberCode) {
      return request({ path: '/members/' + encodeURIComponent(memberCode) + '/procurement/' });
    },

    /**
     * Change a member's mobile number — an Admin's job alone. `expected_mobile` is the number
     * the dialog was opened on; a `409` means somebody changed it since.
     */
    changeMemberMobile: function (memberCode, body) {
      return request({
        path: '/members/' + encodeURIComponent(memberCode) + '/mobile/',
        method: 'POST',
        body: body,
      });
    },

    /** A member's full Aadhaar, for an Admin to check it. Logged against the account. */
    memberAadhaar: function (memberCode) {
      return request({ path: '/members/' + encodeURIComponent(memberCode) + '/aadhaar/' });
    },

    /** Every change the office made to a member's number, newest first. */
    memberMobileHistory: function (memberCode) {
      return request({ path: '/members/' + encodeURIComponent(memberCode) + '/mobile-history/' });
    },

    /**
     * The farmers Maits registered in the field.
     *
     * `/admin/non-members/`, not the `/non-members/` the app uses: that one is scoped to the
     * Mait who created the row, so an admin calling it gets a 403 and an empty screen. Pass
     * `no_card: true` for the queue — the registrations with no Aadhaar image behind them.
     */
    nonMembers: function (query) {
      return request({ path: '/admin/non-members/', query: query });
    },

    /** One of them, with her animals and the card images. The read is audit-logged. */
    nonMember: function (id) {
      return request({ path: '/admin/non-members/' + id + '/' });
    },

    users: function (query) {
      return request({ path: '/admin/users/', query: query });
    },

    /**
     * The zones the dairy is run in, and the BMC/MCCs each one covers.
     *
     * `plants` on a write is the whole membership, not an addition to it — the set this zone
     * holds after saving. That is what makes the tick-boxes on the setup screen mean what
     * they appear to mean.
     */
    zones: function () {
      return request({ path: '/admin/zones/' });
    },

    createZone: function (body) {
      return request({ path: '/admin/zones/', method: 'POST', body: body });
    },

    updateZone: function (id, body) {
      return request({ path: '/admin/zones/' + id + '/', method: 'PATCH', body: body });
    },

    deleteZone: function (id) {
      return request({ path: '/admin/zones/' + id + '/', method: 'DELETE' });
    },

    /**
     * Who runs each zone — their number, and what they have done with it.
     *
     * The zone-scoped accounts only: a head-office Admin has no zone and is not the manager
     * of one. `days` sets how far back the counts on each row look.
     */
    zoneManagers: function (days) {
      return request({ path: '/admin/zones/managers/', query: days ? { days: days } : null });
    },

    /**
     * Set a manager's mobile number from the Zones screen.
     *
     * This one field and no other. It is the number that decides whether the handset app
     * opens for them at all, and the desk that gives somebody a zone is the desk that is
     * asked for it — so it is settable here as well as on Users & roles. Blank means "no
     * app"; their portal password is untouched either way.
     */
    setZoneManagerMobile: function (id, mobileNo) {
      return request({
        path: '/admin/zones/managers/' + id + '/',
        method: 'PATCH',
        body: { mobile_no: mobileNo },
      });
    },

    /**
     * What those managers have actually done, newest first.
     *
     * The same audit rows the Audit log screen reads, turned into sentences by the same code
     * — one implementation, because two would read the same table differently and an office
     * comparing the screens would have no way to tell which was lying.
     */
    zoneActivity: function (query) {
      return request({ path: '/admin/zones/activity/', query: query });
    },

    /**
     * Every BMC/MCC the master data knows about, with its size and the zone holding it.
     *
     * There is no plant master to read: the code and the name arrive on each MPP row, so this
     * is the distinct set across them. An unassigned one is the point of the screen rather
     * than an error — a chilling centre appears the moment SAP first mentions it.
     */
    zonePlants: function () {
      return request({ path: '/admin/zones/plants/' });
    },

    /**
     * The stores approved indents are handed over at, and the BMC/MCCs each one serves.
     *
     * Shaped like zones on purpose — `plants` on a write is the whole set — with the keepers
     * who work each counter and what is on its shelf carried on the row.
     */
    stores: function () {
      return request({ path: '/admin/stores/' });
    },

    createStore: function (body) {
      return request({ path: '/admin/stores/', method: 'POST', body: body });
    },

    updateStore: function (id, body) {
      return request({ path: '/admin/stores/' + id + '/', method: 'PATCH', body: body });
    },

    deleteStore: function (id) {
      return request({ path: '/admin/stores/' + id + '/', method: 'DELETE' });
    },

    /** Every BMC/MCC, with the store that serves it — the list the store editor ticks from. */
    storePlants: function () {
      return request({ path: '/admin/stores/plants/' });
    },

    /** A keeper's account: a name and the number they sign in to the app with. */
    addStoreKeeper: function (storeId, body) {
      return request({
        path: '/admin/stores/' + storeId + '/keepers/',
        method: 'POST',
        body: body,
      });
    },

    /** A store's shelf — every item, on hand, packed and free — and what it can be stocked with. */
    storeStock: function (storeId) {
      return request({ path: '/admin/stores/' + storeId + '/stock/' });
    },

    /**
     * Change one item on a store's shelf. `mode` is `receive` (a delivery, which adds) or
     * `count` (what was physically counted, which replaces).
     */
    updateStoreStock: function (storeId, body) {
      return request({ path: '/admin/stores/' + storeId + '/stock/', method: 'POST', body: body });
    },

    removeStoreKeeper: function (storeId, userId) {
      return request({
        path: '/admin/stores/' + storeId + '/keepers/' + userId + '/remove/',
        method: 'POST',
        body: {},
      });
    },

    /**
     * Sign-in codes for field users whose SMS did not arrive. `state` is `open` (asks
     * waiting and codes live) or `all`.
     */
    superOtps: function (query) {
      return request({ path: '/admin/super-otp/', query: query });
    },

    /** Generate the code for an ask. The response carries `code` — the only time it does. */
    issueSuperOtp: function (id) {
      return request({ path: '/admin/super-otp/' + id + '/issue/', method: 'POST', body: {} });
    },

    /** A code for somebody who phoned rather than asking from the app. */
    issueSuperOtpForNumber: function (mobileNo) {
      return request({
        path: '/admin/super-otp/issue-for-number/',
        method: 'POST',
        body: { mobile_no: mobileNo },
      });
    },

    /** A farmer code for a Mait with no signal, checked on their phone (accounts.field_codes). */
    issueFieldCode: function (body) {
      return request({ path: '/admin/super-otp/field-code/', method: 'POST', body: body });
    },

    declineSuperOtp: function (id, reason) {
      return request({
        path: '/admin/super-otp/' + id + '/decline/',
        method: 'POST',
        body: { reason: reason || '' },
      });
    },

    /** Zones ranked by the work done in them, for the panel head office reads. */
    zonePerformance: function (query) {
      return request({ path: '/dashboard/zones/', query: query });
    },

    request: request,
  };
})(window.MaitAI, jQuery);
