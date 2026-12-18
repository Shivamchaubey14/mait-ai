/**
 * AI Service Verification & Fraud Monitoring.
 *
 * The desk where flagged proof photos are looked at and a verdict is recorded. The verification
 * itself has already run on the server by the time a row appears here — this screen never scores a
 * photo, it reads the result, shows the evidence, and takes a reviewer's decision with a reason.
 *
 * A verdict here is evidence for a person's decision about a Mait, not the decision: it moves no
 * money and does not reopen the event. That is why the money tile is what was already recorded
 * against flagged events, not a figure this screen invents.
 */

(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;
  const api = MaitAI.api;
  const PAGE = 50;

  /* Risk → the tile/badge tone the rest of the portal already uses. */
  const RISK_TONE = { critical: 'bad', high: 'bad', medium: 'warn', low: 'good' };
  const RISK_LABEL = { critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low' };

  const DECISIONS = [
    { value: 'approved', label: 'Approve — evidence is genuine' },
    { value: 'rejected', label: 'Reject — evidence does not stand up' },
    { value: 'recapture', label: 'Request recapture' },
    { value: 'escalated', label: 'Escalate for investigation' },
    { value: 'inconclusive', label: 'Inconclusive' },
  ];
  const DECISION_LABEL = DECISIONS.reduce(function (map, d) {
    map[d.value] = d.label.split(' — ')[0];
    return map;
  }, {});

  const state = {
    risk: '',
    reviewed: 'false',
    search: '',
    from: '',
    to: '',
    offset: 0,
    total: 0,
    rows: [],
  };

  function showError(problem) {
    $('#alert-region').html(
      $('<div class="alert alert--error"></div>').text(api.problemToLines(problem)[0])
    );
  }

  function clearError() {
    $('#alert-region').empty();
  }

  function escape(value) {
    return ui.escapeHtml(value);
  }

  // ------------------------------------------------------------------------------------
  // Summary tiles
  // ------------------------------------------------------------------------------------
  function loadSummary() {
    return api
      .request({ path: '/admin/ai-verification/summary/' })
      .done(function (data) {
        $('[data-kpi="total"]').text(ui.number(data.total));
        $('[data-kpi="total-foot"]').text(ui.number(data.by_status.pending) + ' still processing');
        $('[data-kpi="flagged"]').text(ui.number(data.flagged));
        $('[data-kpi="pending-review"]').text(ui.number(data.pending_review));
        $('[data-kpi="duplicates"]').text(ui.number(data.duplicate_events));
        $('[data-kpi="duplicates-foot"]').text(
          ui.number(data.exact_duplicate_events) + ' exact match'
        );
        // Nothing to open when nothing collides: the line stays, quieter, and the card stops
        // reacting (verification.css).
        $('#open-dupes').prop('disabled', !data.duplicate_events);
        $('#open-dupes-label').text(data.duplicate_events ? 'See the photos' : 'None on file');

        // The tile is the whole recorded value behind flagged bands; the exposure dict is keyed by
        // band for anyone who wants the split later.
        const exposure = Object.keys(data.exposure || {}).reduce(function (sum, band) {
          return sum + Number(data.exposure[band] || 0);
        }, 0);
        $('[data-kpi="exposure"]').text(ui.money(exposure));

        renderSelfieSummary(data.selfies || {});
      })
      .fail(showError);
  }

  // ------------------------------------------------------------------------------------
  // Queue
  // ------------------------------------------------------------------------------------
  function query() {
    const params = [];
    // "All flagged" (no band chosen) means medium-and-up; a specific chip filters to that band,
    // low included, so a reviewer can audit what the engine waved through.
    if (state.risk) {
      params.push('risk_level=' + encodeURIComponent(state.risk));
    } else {
      params.push('flagged=true');
    }
    if (state.reviewed !== '') {
      params.push('reviewed=' + state.reviewed);
    }
    if (state.search) {
      params.push('search=' + encodeURIComponent(state.search));
    }
    if (state.from) {
      params.push('from_date=' + state.from);
    }
    if (state.to) {
      params.push('to_date=' + state.to);
    }
    params.push('limit=' + PAGE);
    params.push('offset=' + state.offset);
    return '/admin/ai-verification/?' + params.join('&');
  }

  function loadList(reset) {
    if (reset) {
      state.offset = 0;
      state.rows = [];
    }
    return api
      .request({ path: query() })
      .done(function (data) {
        clearError();
        state.total = data.count;
        state.rows = state.rows.concat(data.results || []);
        renderRows();
      })
      .fail(showError);
  }

  function riskBadge(level) {
    const tone = RISK_TONE[level] || 'info';
    return (
      '<span class="pill pill--' + tone + '">' + escape(RISK_LABEL[level] || level) + '</span>'
    );
  }

  function renderRows() {
    const $body = $('#rows').empty();
    $('[data-count="rows"]').text(ui.number(state.total));

    if (!state.rows.length) {
      $body.append(
        '<tr><td colspan="9" class="table__empty">Nothing here — no evidence matches these ' +
          'filters.</td></tr>'
      );
      $('.pager').attr('hidden', true);
      return;
    }

    state.rows.forEach(function (row) {
      const thumb = api.mediaUrl(row.thumbnail_url);
      const when = ui.dateTime(row.performed_at || row.created_at);
      const reason = (row.reasons && row.reasons[0]) || '';
      const reviewed = row.reviewed
        ? '<span class="pill pill--good">' +
          escape(DECISION_LABEL[row.review_decision] || 'Reviewed') +
          '</span>'
        : '<button class="btn btn--soft btn--sm" type="button" data-review="' +
          row.event_id +
          '">Review</button>';

      const $tr = $(
        '<tr>' +
          '<td>' +
          riskBadge(row.risk_level) +
          '</td>' +
          '<td class="verif__thumb-cell"></td>' +
          '<td>' +
          escape(when) +
          '</td>' +
          '<td>' +
          escape(row.mait_name) +
          '</td>' +
          '<td>' +
          escape(row.mpp_name || row.mpp_code) +
          '</td>' +
          '<td>' +
          escape(row.owner_name) +
          '</td>' +
          '<td class="table__num">' +
          ui.number(row.duplicate_count) +
          '</td>' +
          '<td class="verif__reason">' +
          escape(reason) +
          '</td>' +
          '<td>' +
          reviewed +
          '</td>' +
          '</tr>'
      );

      if (thumb) {
        $('<img class="verif__thumb" alt="Proof photo">')
          .attr('src', thumb)
          .attr('data-detail', row.event_id)
          .appendTo($tr.find('.verif__thumb-cell'));
      } else {
        $tr.find('.verif__thumb-cell').text('—');
      }
      $body.append($tr);
    });

    $('.pager').attr('hidden', state.rows.length >= state.total);
  }

  // ------------------------------------------------------------------------------------
  // Evidence detail
  // ------------------------------------------------------------------------------------
  const detail = document.getElementById('detail');
  let detailEventId = null;

  function photoFigure(url, label, altText) {
    const src = api.mediaUrl(url);
    if (!src) {
      return (
        '<figure class="verif__photo verif__photo--empty"><div class="verif__photo-blank">' +
        'No photo</div><figcaption>' +
        escape(label) +
        '</figcaption></figure>'
      );
    }
    return (
      '<figure class="verif__photo"><img src="' +
      escape(src) +
      '" alt="' +
      escape(altText) +
      '" data-photo="' +
      escape(url) +
      '"><figcaption>' +
      escape(label) +
      '</figcaption></figure>'
    );
  }

  function detectedPill(part) {
    if (!part || typeof part !== 'object') {
      return '<span class="pill">—</span>';
    }
    const conf =
      part.confidence === undefined || part.confidence === null
        ? ''
        : ' (' + Math.round(part.confidence * 100) + '%)';
    return part.detected
      ? '<span class="pill pill--good">Detected' + conf + '</span>'
      : '<span class="pill pill--warn">Not seen' + conf + '</span>';
  }

  /**
   * Lighting and person/animal detection, read from `checks.object_detection`. Surfaced plainly
   * because the night rule lives or dies here: a reviewer must see "low light — inconclusive" so a
   * genuine evening capture is not rejected for being dark.
   */
  function renderDetection(checks) {
    const det = checks && checks.object_detection;
    if (!det) {
      return '';
    }
    if (det.status === 'not_run') {
      const note = det.note || 'Object detection is not run in this build.';
      return (
        '<p class="verif__muted">' +
        escape(/^object detection/i.test(note) ? note : 'Object detection: ' + note) +
        (det.low_light === true ? ' · captured in low light (evening/night).' : '') +
        '</p>'
      );
    }
    const light =
      det.low_light === true
        ? '<span class="pill pill--warn">Low light</span>'
        : '<span class="pill pill--good">Well lit</span>';
    const inconclusive = det.quality === 'inconclusive_low_light';
    return (
      '<div class="verif__detection">' +
      '<p><strong>Lighting:</strong> ' +
      light +
      (det.brightness !== undefined && det.brightness !== null
        ? ' <span class="verif__muted">(luma ' + escape(det.brightness) + '/255)</span>'
        : '') +
      '</p>' +
      '<p><strong>Person:</strong> ' +
      detectedPill(det.person) +
      ' &nbsp; <strong>Animal:</strong> ' +
      detectedPill(det.animal) +
      '</p>' +
      (inconclusive
        ? '<p class="verif__muted">' +
          escape(
            det.note ||
              'Low light (evening/night AI is routine) — content could not be confirmed; ' +
                'treated as inconclusive, not missing.'
          ) +
          '</p>'
        : '') +
      '<p class="verif__muted">AI gun, gloves, Mait & animal: see the selfie check.</p>' +
      '</div>'
    );
  }

  function renderDuplicates(duplicates) {
    if (!duplicates || !duplicates.length) {
      return '<p class="verif__muted">No other event carries a matching photo.</p>';
    }
    const cards = duplicates.map(function (d) {
      const thumb = api.mediaUrl(d.thumbnail_url);
      const kind =
        d.kind === 'exact' ? 'Exact copy' : 'Near-identical (distance ' + d.distance + ')';
      const img = thumb
        ? '<img src="' +
          escape(thumb) +
          '" alt="Matching photo" data-photo="' +
          escape(d.photo_url) +
          '">'
        : '<div class="verif__photo-blank">No photo</div>';
      return (
        '<div class="verif__dupe">' +
        img +
        '<div><p class="verif__dupe-kind">' +
        escape(kind) +
        '</p>' +
        '<p class="verif__muted">Event #' +
        escape(d.matched_event_id) +
        ' · ' +
        escape(d.mait_name || '—') +
        ' · ' +
        escape(ui.dateTime(d.performed_at)) +
        '</p></div></div>'
      );
    });
    return '<div class="verif__dupes">' + cards.join('') + '</div>';
  }

  function renderHistory(reviews) {
    if (!reviews || !reviews.length) {
      return '<p class="verif__muted">No verdict recorded yet.</p>';
    }
    const items = reviews.map(function (r) {
      return (
        '<li><p class="verif__history-head"><strong>' +
        escape(DECISION_LABEL[r.decision] || r.decision) +
        '</strong> · ' +
        escape(r.actor || 'Unknown') +
        ' · ' +
        escape(ui.dateTime(r.created_at)) +
        '</p>' +
        '<p class="verif__muted">' +
        escape(r.note) +
        '</p></li>'
      );
    });
    return '<ul class="verif__history">' + items.join('') + '</ul>';
  }

  function renderReviewForm(data) {
    const options = DECISIONS.map(function (d) {
      const selected = data.review.decision === d.value ? ' selected' : '';
      return '<option value="' + d.value + '"' + selected + '>' + escape(d.label) + '</option>';
    }).join('');
    return (
      '<form class="verif__form" id="review-form">' +
      '<label class="verif__field"><span>Verdict</span>' +
      '<select class="input" id="review-decision">' +
      options +
      '</select></label>' +
      '<label class="verif__field"><span>Reason <em>(required)</em></span>' +
      '<textarea class="input" id="review-note" rows="3" ' +
      'placeholder="What made you decide this? This is kept as the audit record."></textarea>' +
      '</label>' +
      '<div class="verif__form-actions">' +
      '<button class="btn btn--primary" type="submit" id="review-submit">Record verdict</button>' +
      '</div></form>'
    );
  }

  function gpsLine(event) {
    if (event.gps_lat === null || event.gps_lat === undefined) {
      return 'No location recorded';
    }
    const source = event.gps_source ? ' · ' + event.gps_source : '';
    return event.gps_lat + ', ' + event.gps_lng + source;
  }

  // The panel-head glyphs, drawn the way the portal's other panel icons are (24-unit box,
  // 1.7 stroke, currentColor) so the tone class colours them.
  const ICON = {
    photos: 'M4 8h3l2-3h6l2 3h3v11H4zM12 16.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7',
    flag: 'M5 21V4M5 4h12l-2.5 4L17 12H5',
    detect: 'M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6',
    dupes: 'M9 9h11v11H9zM5 15H4V4h11v1',
    verdict: 'M12 3a9 9 0 1 0 9 9M8.5 12.5l2.5 2.5L21 5',
    history: 'M3 12a9 9 0 1 0 2.6-6.4L3 8M3 3v5h5M12 7.5V12l3.5 2',
    selfie: 'M12 13a4 4 0 1 0 0-8 4 4 0 0 0 0 8M5 21a7 7 0 0 1 14 0M4 4l16 16',
  };

  /**
   * One evidence card in the portal's own `.panel` construction: a head with the tone chip and
   * the title, an optional count on the right, then the body. `tone` tints the whole card
   * (`panel--tinted`) for the one card whose colour is a state — why it was flagged.
   */
  function panel(opts) {
    const tinted = opts.tone ? ' panel--tinted panel--' + opts.tone : '';
    const count =
      opts.count === undefined || opts.count === null
        ? ''
        : '<span class="panel__count">' + escape(opts.count) + '</span>';
    return (
      '<section class="panel' +
      tinted +
      '" aria-label="' +
      escape(opts.title) +
      '">' +
      '<div class="panel__head"><h3 class="panel__title">' +
      '<span class="panel__icon" aria-hidden="true">' +
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
      'stroke-linecap="round" stroke-linejoin="round"><path d="' +
      ICON[opts.icon] +
      '"/></svg></span>' +
      escape(opts.title) +
      '</h3>' +
      count +
      '</div>' +
      opts.body +
      '</section>'
    );
  }

  function fact(label, value, missingText) {
    const missing = value === null || value === undefined || value === '';
    return (
      '<div class="verif__fact"><dt>' +
      escape(label) +
      '</dt><dd' +
      (missing ? ' class="is-missing">' + escape(missingText) : '>' + escape(value)) +
      '</dd></div>'
    );
  }

  function renderDetail(data) {
    const event = data.event;
    const score =
      data.risk_score === null || data.risk_score === undefined
        ? ''
        : '<span class="verif__score">Score ' + escape(data.risk_score) + '</span>';
    $('#detail-title').html('Evidence ' + riskBadge(data.risk_level) + score);
    $('#detail-sub').text(
      (event.mait_name || '—') +
        ' · ' +
        (event.mpp_name || event.mpp_code || '—') +
        ' · ' +
        ui.dateTime(event.performed_at || event.created_at)
    );

    const reasons =
      data.reasons && data.reasons.length
        ? '<ul class="verif__reasons">' +
          data.reasons
            .map(function (r) {
              return '<li>' + escape(r) + '</li>';
            })
            .join('') +
          '</ul>'
        : '<p class="verif__muted">No risk reasons on file.</p>';

    const located = event.gps_lat === null || event.gps_lat === undefined ? null : gpsLine(event);
    const evidence = panel({
      title: 'Photos',
      icon: 'photos',
      body:
        '<div class="verif__photos">' +
        photoFigure(event.proof_photo_url, 'AI proof photo', 'Proof photo') +
        photoFigure(event.animal_photo_url, 'Animal at registration', 'Registration photo') +
        '</div>' +
        '<dl class="verif__facts">' +
        fact('Farmer', event.owner_name, 'Not recorded') +
        fact('Straw', event.straw_unique_no, 'Not recorded') +
        fact('Location', located, 'No location recorded') +
        '</dl>',
    });

    const duplicates = data.duplicates || [];
    const checks =
      panel({
        title: 'Why it was flagged',
        icon: 'flag',
        tone: RISK_TONE[data.risk_level] || 'info',
        count: data.reasons && data.reasons.length ? data.reasons.length : null,
        body: reasons,
      }) +
      panel({ title: 'Lighting & detection', icon: 'detect', body: renderDetection(data.checks) }) +
      panel({
        title: 'Duplicate photos',
        icon: 'dupes',
        count: duplicates.length ? duplicates.length : null,
        body: renderDuplicates(duplicates),
      }) +
      panel({
        title: 'Selfie check',
        icon: 'selfie',
        tone: (data.photo_checks || []).length ? 'bad' : null,
        count: (data.photo_checks || []).length ? data.photo_checks.length : null,
        body: renderPhotoChecks(data.photo_checks || [], data.checks),
      });

    const reviews = data.reviews || [];
    const decide =
      panel({ title: 'Record a verdict', icon: 'verdict', body: renderReviewForm(data) }) +
      panel({
        title: 'Review history',
        icon: 'history',
        count: reviews.length ? reviews.length : null,
        body: renderHistory(reviews),
      });

    const $body = $('#detail-body');
    $body.html(
      '<div class="verif__grid">' +
        '<div class="verif__col">' +
        evidence +
        '</div>' +
        '<div class="verif__col">' +
        checks +
        '</div>' +
        '<div class="verif__col verif__col--decide">' +
        decide +
        '</div>' +
        '</div>'
    );

    // A photo whose file is gone shows the same blank tile as one never taken, never the
    // browser's broken-image box. `error` does not bubble, so it is bound per image.
    $body.find('img').one('error', function () {
      $(this)
        .removeAttr('data-photo')
        .replaceWith('<div class="verif__photo-blank">Photo not available</div>');
    });
  }

  function openDetail(eventId) {
    detailEventId = eventId;
    $('#detail-body').scrollTop(0).html('<p class="verif__muted">Loading evidence…</p>');
    if (detail && !detail.open) {
      detail.showModal();
    }
    api
      .request({ path: '/admin/ai-verification/' + eventId + '/' })
      .done(renderDetail)
      .fail(function (problem) {
        $('#detail-body').html(
          '<p class="alert alert--error">' + escape(api.problemToLines(problem)[0]) + '</p>'
        );
      });
  }

  function submitReview() {
    const decision = $('#review-decision').val();
    const note = $('#review-note').val();
    if (!note || !note.trim()) {
      $('#review-note').addClass('input--error').focus();
      return;
    }
    const $btn = $('#review-submit').prop('disabled', true).text('Recording…');
    api
      .request({
        path: '/admin/ai-verification/' + detailEventId + '/review/',
        method: 'POST',
        body: { decision: decision, note: note.trim() },
      })
      .done(function () {
        if (detail && detail.open) {
          detail.close();
        }
        // The row's state changed (now reviewed); the tiles' pending-review count did too.
        loadList(true);
        loadSummary();
        // A verified selfie leaves "To verify" for "Verified".
        loadSelfies(true);
      })
      .fail(function (problem) {
        $btn.prop('disabled', false).text('Record verdict');
        $('#detail-body')
          .find('> .alert')
          .remove()
          .end()
          .prepend(
            '<p class="alert alert--error">' + escape(api.problemToLines(problem)[0]) + '</p>'
          )
          .scrollTop(0);
      });
  }

  // ------------------------------------------------------------------------------------
  // Wiring
  // ------------------------------------------------------------------------------------
  let searchTimer = null;

  // ------------------------------------------------------------------------------------
  // Duplicate photos — the list behind the tile
  // ------------------------------------------------------------------------------------
  // One row per event whose proof photo collides with another event's. Opening a row puts the
  // photo beside the ones it matches: a count on a tile says something is wrong, the pictures
  // say what. Same shape as the dashboard's queues (queue-modal.js): rows that open in place,
  // one at a time, and nothing left loaded once the dialog closes.
  const dupesDialog = document.getElementById('dupes');
  const dupes = { kind: '', offset: 0, total: 0, exact: 0, rows: [] };

  const CHEVRON =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M9 6l6 6-6 6" /></svg>';

  const MATCH_KIND = {
    exact: { label: 'Exact copy', tone: 'bad' },
    near: { label: 'Near-identical', tone: 'warn' },
  };

  function plural(n, one, many) {
    return ui.number(n) + ' ' + (n === 1 ? one : many);
  }

  function dupesQuery() {
    const params = ['limit=' + PAGE, 'offset=' + dupes.offset];
    if (dupes.kind) {
      params.push('kind=' + dupes.kind);
    }
    return '/admin/ai-verification/duplicates/?' + params.join('&');
  }

  function loadDupes(reset) {
    const $list = $('#dupes-list');
    if (reset) {
      dupes.offset = 0;
      dupes.rows = [];
      $list.attr('aria-busy', 'true').html('<p class="queue__empty">Loading duplicate photos…</p>');
    }
    return api
      .request({ path: dupesQuery() })
      .done(function (data) {
        dupes.total = data.count;
        dupes.exact = data.exact_events;
        dupes.rows = dupes.rows.concat(data.results || []);
        renderDupes();
      })
      .fail(function (problem) {
        $list
          .removeAttr('aria-busy')
          .html('<p class="queue__empty">' + escape(api.problemToLines(problem)[0]) + '</p>');
      });
  }

  function dupeThumb(url, alt) {
    const src = api.mediaUrl(url);
    return src
      ? '<img src="' + escape(src) + '" alt="' + escape(alt) + '" loading="lazy">'
      : '<span class="verif__photo-blank">No photo</span>';
  }

  function dupeRow(row, index) {
    const exact = row.exact_count
      ? '<small>' + plural(row.exact_count, 'exact copy', 'exact copies') + '</small>'
      : '';
    return (
      '<article class="queue__entry" data-index="' +
      index +
      '">' +
      '<button class="queue__summary verif__dupe-summary" type="button" aria-expanded="false">' +
      '<span class="queue__chevron" aria-hidden="true">' +
      CHEVRON +
      '</span>' +
      '<span class="verif__dupe-thumb">' +
      dupeThumb(row.thumbnail_url || row.photo_url, 'Proof photo') +
      '</span>' +
      '<span class="queue__who">' +
      ui.identity(row.mait_name || '—', row.mpp_name || row.mpp_code) +
      '</span>' +
      '<span class="verif__dupe-owner">' +
      escape(row.owner_name || '') +
      '</span>' +
      '<span class="queue__when">' +
      escape(row.performed_at ? ui.dateTime(row.performed_at) : '') +
      '</span>' +
      '<span>' +
      riskBadge(row.risk_level) +
      '</span>' +
      '<span class="verif__dupe-count">' +
      plural(row.matches.length, 'match', 'matches') +
      exact +
      '</span>' +
      '</button></article>'
    );
  }

  function renderDupes() {
    const $list = $('#dupes-list').removeAttr('aria-busy');
    const scope = {
      '': ' with a matching photo · ' + ui.number(dupes.exact) + ' with an exact copy',
      exact: ' with an exact copy on another event',
      near: ' with a near-identical photo on another event',
    };
    $('#dupes-tally').text(plural(dupes.total, 'event', 'events') + scope[dupes.kind]);
    if (!dupes.rows.length) {
      $list.html(
        '<p class="queue__empty">' +
          (dupes.kind ? 'No events with this kind of match.' : 'No duplicate photos on file.') +
          '</p>'
      );
      return;
    }
    let html = dupes.rows.map(dupeRow).join('');
    if (dupes.rows.length < dupes.total) {
      html +=
        '<div class="verif__dupe-more"><button class="btn btn--soft" type="button" ' +
        'id="dupes-more">Show more</button></div>';
    }
    $list.html(html);
  }

  /** This photo, then every photo it matches: the order the lightbox steps through them. */
  function dupeGallery(row) {
    const items = [
      {
        src: api.mediaUrl(row.photo_url),
        alt: 'Proof photo',
        caption: 'This event · ' + (row.mait_name || '') + ' · ' + ui.dateTime(row.performed_at),
      },
    ];
    row.matches.forEach(function (m) {
      items.push({
        src: api.mediaUrl(m.photo_url),
        alt: 'Matching photo',
        caption:
          (MATCH_KIND[m.kind] || MATCH_KIND.near).label +
          ' · event #' +
          m.matched_event_id +
          ' · ' +
          (m.mait_name || '') +
          ' · ' +
          ui.dateTime(m.performed_at),
      });
    });
    return items;
  }

  function dupeFigure(url, index, alt, caption) {
    return (
      '<figure class="verif__dupe-figure">' +
      '<button class="verif__dupe-photo" type="button" data-dupe-photo="' +
      index +
      '" aria-label="Open ' +
      escape(alt.toLowerCase()) +
      ' full size">' +
      dupeThumb(url, alt) +
      '</button>' +
      '<figcaption>' +
      caption +
      '</figcaption>' +
      '</figure>'
    );
  }

  function dupeDetail(row) {
    const self = dupeFigure(
      row.photo_url || row.thumbnail_url,
      0,
      'Proof photo',
      '<strong>Event #' +
        row.event_id +
        '</strong>' +
        '<span>' +
        escape(row.owner_name || '') +
        '</span>' +
        '<span>' +
        escape(ui.dateTime(row.performed_at)) +
        '</span>'
    );
    const matches = row.matches
      .map(function (m, i) {
        const kind = MATCH_KIND[m.kind] || MATCH_KIND.near;
        return (
          '<li>' +
          dupeFigure(
            m.thumbnail_url || m.photo_url,
            i + 1,
            'Matching photo',
            '<span class="verif__dupe-tags">' +
              ui.pill(kind.label, kind.tone) +
              (m.kind === 'near' ? '<span>distance ' + escape(m.distance) + '</span>' : '') +
              '</span>' +
              '<strong>Event #' +
              m.matched_event_id +
              '</strong>' +
              '<span>' +
              escape(m.mait_name || '') +
              '</span>' +
              '<span>' +
              escape(ui.dateTime(m.performed_at)) +
              '</span>'
          ) +
          '</li>'
        );
      })
      .join('');
    return (
      '<div class="queue__detail verif__dupe-detail">' +
      '<div>' +
      '<p class="verif__dupe-heading">This photo</p>' +
      self +
      '<button class="btn btn--soft btn--sm verif__dupe-evidence" type="button" ' +
      'data-dupe-evidence="' +
      row.event_id +
      '">Open evidence</button>' +
      '</div>' +
      '<div>' +
      '<p class="verif__dupe-heading">Matches ' +
      plural(row.matches.length, 'photo', 'photos') +
      ' on other events</p>' +
      '<ul class="verif__dupe-grid">' +
      matches +
      '</ul>' +
      '</div>' +
      '</div>'
    );
  }

  function toggleDupe($entry) {
    const open = $entry.hasClass('is-open');
    // One at a time, as on the dashboard: two open rows is two answers to a question about one.
    $('#dupes-list')
      .find('.queue__entry')
      .removeClass('is-open')
      .find('.queue__summary')
      .attr('aria-expanded', 'false');
    $('#dupes-list').find('.queue__detail').remove();
    if (open) {
      return;
    }
    const row = dupes.rows[Number($entry.data('index'))];
    if (!row) {
      return;
    }
    $entry.addClass('is-open').find('.queue__summary').attr('aria-expanded', 'true');
    const $detail = $(dupeDetail(row)).appendTo($entry);
    // A file that is gone gets the portal's blank tile, not a broken-image icon.
    $detail.find('img').one('error', function () {
      $(this).replaceWith('<span class="verif__photo-blank">Photo not available</span>');
    });
  }

  function openDupes() {
    dupes.kind = '';
    $('[data-dupes-kind]')
      .removeClass('is-active')
      .filter('[data-dupes-kind=""]')
      .addClass('is-active');
    if (dupesDialog && !dupesDialog.open) {
      dupesDialog.showModal();
    }
    loadDupes(true);
  }

  function wireDupes() {
    const $dialog = $(dupesDialog);

    $('#open-dupes').on('click', openDupes);
    $('#dupes-close').on('click', function () {
      dupesDialog.close();
    });

    $dialog.on('click', '[data-dupes-kind]', function () {
      $('[data-dupes-kind]').removeClass('is-active');
      $(this).addClass('is-active');
      dupes.kind = $(this).attr('data-dupes-kind') || '';
      loadDupes(true);
    });

    $dialog.on('click', '.queue__summary', function () {
      toggleDupe($(this).closest('.queue__entry'));
    });

    $dialog.on('click', '#dupes-more', function () {
      $(this).prop('disabled', true).text('Loading…');
      dupes.offset += PAGE;
      loadDupes(false);
    });

    $dialog.on('click', '[data-dupe-photo]', function () {
      const row = dupes.rows[Number($(this).closest('.queue__entry').data('index'))];
      if (row && MaitAI.lightbox) {
        MaitAI.lightbox.open(dupeGallery(row), Number($(this).data('dupe-photo')));
      }
    });

    // Stacks the evidence view over this list, so closing it comes back here with the row
    // still open.
    $dialog.on('click', '[data-dupe-evidence]', function () {
      openDetail($(this).data('dupe-evidence'));
    });

    // Clicking the dark area outside closes it, as on the dashboard's queues.
    $dialog.on('click', function (e) {
      if (e.target !== dupesDialog) {
        return;
      }
      const r = dupesDialog.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) {
        dupesDialog.close();
      }
    });

    // Nothing left loaded behind a closed dialog: these rows carry farmers' and Maits' names.
    $dialog.on('close', function () {
      $('#dupes-list').empty();
      dupes.rows = [];
    });
  }

  function wire() {
    $('[data-chips="risk"]').on('click', '.chip', function () {
      $('[data-chips="risk"] .chip').removeClass('is-active');
      $(this).addClass('is-active');
      state.risk = $(this).data('risk') || '';
      loadList(true);
    });

    $('#reviewed').on('change', function () {
      state.reviewed = $(this).val();
      loadList(true);
    });

    $('#search').on('input', function () {
      const value = $(this).val();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () {
        state.search = value.trim();
        loadList(true);
      }, 300);
    });

    $('#from-date').on('change', function () {
      state.from = $(this).val();
      loadList(true);
    });
    $('#to-date').on('change', function () {
      state.to = $(this).val();
      loadList(true);
    });

    $('#more').on('click', function () {
      state.offset += PAGE;
      loadList(false);
    });

    $('#refresh').on('click', function () {
      loadSummary();
      loadList(true);
    });

    // A row's thumbnail or its Review button both open the evidence; a thumbnail inside the
    // dialog opens the full photo in the shared lightbox.
    $('#rows').on('click', '[data-review]', function () {
      openDetail($(this).data('review'));
    });
    $('#rows').on('click', '[data-detail]', function () {
      openDetail($(this).data('detail'));
    });

    $('#detail-close').on('click', function () {
      if (detail && detail.open) {
        detail.close();
      }
    });
    $('#detail-body').on('submit', '#review-form', function (e) {
      e.preventDefault();
      submitReview();
    });
    $('#detail-body').on('click', '[data-photo]', function () {
      const src = api.mediaUrl($(this).data('photo'));
      if (src && MaitAI.lightbox) {
        MaitAI.lightbox.open([{ src: src, alt: 'Evidence photo', caption: '' }], 0);
      }
    });
  }

  // ------------------------------------------------------------------------------------
  // Selfie taken — proof photos the server's AI check refused (apps.ai_events.photo_gate)
  // ------------------------------------------------------------------------------------
  const MISSING_LABEL = {
    technician: 'Mait',
    gloves: 'Gloves',
    ai_gun: 'AI gun',
    animal: 'Animal',
  };
  const OUTCOME = {
    rejected: { label: 'Refused', tone: 'bad' },
    accepted_after_limit: { label: 'Let through for review', tone: 'warn' },
    flagged: { label: 'Accepted · flagged', tone: 'warn' },
  };

  /** The office's verdict on a flagged photo (the event's review decision). */
  const REVIEW = {
    approved: 'good',
    rejected: 'bad',
    recapture: 'bad',
    escalated: 'warn',
    inconclusive: 'info',
  };

  const selfies = {
    rows: [],
    total: 0,
    offset: 0,
    outcome: '',
    review: 'pending',
    search: '',
    timer: null,
  };

  /**
   * The scanner's words and state, from the summary's `selfies.gate`. It only animates when the
   * check is truly running, so "AI is checking" on this page is never a decoration over nothing.
   */
  function renderGate(gate) {
    let state = 'off';
    let title = 'AI photo check is off';
    let note = 'Photos are accepted without the check. Set PHOTO_GATE_MODE=flag on the server.';
    if (gate && gate.mode && gate.mode !== 'off') {
      if (!gate.online) {
        state = 'offline';
        title = 'AI model not reachable';
        note = 'Ollama is not answering on the server, so photos are accepted unchecked for now.';
      } else if (!gate.model_ready) {
        const dl = gate.download || {};
        state = 'not_ready';
        if (dl.status === 'downloading') {
          title = 'Downloading the AI model… ' + (dl.percent || 0) + '%';
          note =
            'The server is fetching ' +
            (gate.model || 'the model') +
            ' by itself. Photos are accepted unchecked until it is ready.';
        } else if (dl.status === 'failed') {
          title = 'AI model download failed — retrying';
          note =
            'The server could not fetch ' +
            (gate.model || 'the model') +
            ' (' +
            (dl.error || 'network') +
            '). It tries again on its own; photos are accepted unchecked meanwhile.';
        } else {
          title = 'Installing the AI model';
          note =
            'The server is starting the download of ' +
            (gate.model || 'the model') +
            '. Photos are accepted unchecked until it is ready.';
        }
      } else if (gate.mode === 'flag') {
        state = 'running';
        title = 'AI is checking every proof photo';
        note =
          'Nothing is refused: the Mait completes the AI, and every selfie or incomplete photo ' +
          'comes to Selfie taken for you to verify. Model: ' +
          gate.model +
          ', on this server.';
      } else {
        state = 'running';
        title = 'AI is checking every proof photo';
        note =
          'Each new photo is scanned on the server before it is accepted; a selfie is refused ' +
          'on the spot. Model: ' +
          gate.model +
          ', running on the server.';
      }
    }
    $('#gate-scan').attr('data-gate', state);
    // While the model installs itself, look again every 10 s so the card follows it.
    clearTimeout(renderGate.timer);
    if (state === 'not_ready') {
      renderGate.timer = setTimeout(loadSummary, 10000);
    }
    $('#gate-state').text(title);
    $('#gate-note').text(note);
  }

  function renderSelfieSummary(data) {
    const total = data.total || 0;
    $('[data-kpi="selfies"]').text(ui.number(total));
    const toVerify = data.to_verify || 0;
    $('[data-kpi="selfies-foot"]').text(
      total
        ? (toVerify ? ui.number(toVerify) + ' to verify · ' : 'All verified · ') +
            plural(data.maits || 0, 'Mait', 'Maits') +
            ' · ' +
            ui.number(data.today || 0) +
            ' today'
        : 'None caught yet'
    );
    $('[data-selfie-count="pending"]').text(toVerify ? ui.number(toVerify) : '');
    $('#open-selfies').prop('disabled', !total);
    $('#open-selfies-label').text(total ? 'See the photos' : 'None on file');
    renderGate(data.gate);
  }

  function selfieQuery() {
    const params = ['limit=' + PAGE, 'offset=' + selfies.offset];
    if (selfies.outcome) {
      params.push('outcome=' + encodeURIComponent(selfies.outcome));
    }
    if (selfies.review) {
      params.push('review=' + encodeURIComponent(selfies.review));
    }
    if (selfies.search) {
      params.push('search=' + encodeURIComponent(selfies.search));
    }
    return params.join('&');
  }

  function loadSelfies(reset) {
    if (reset) {
      selfies.offset = 0;
      selfies.rows = [];
    }
    $('#selfie-grid').attr('aria-busy', 'true');
    return api
      .request({ path: '/admin/ai-verification/selfies/?' + selfieQuery() })
      .done(function (data) {
        selfies.total = data.count;
        selfies.rows = selfies.rows.concat(data.results);
        selfies.offset = selfies.rows.length;
        renderSelfies();
      })
      .fail(showError)
      .always(function () {
        $('#selfie-grid').attr('aria-busy', 'false');
      });
  }

  function missingChips(missing) {
    if (!missing || !missing.length) {
      return '';
    }
    return (
      '<span class="verif__selfie-missing">' +
      missing
        .map(function (m) {
          return ui.pill('No ' + (MISSING_LABEL[m] || m).toLowerCase(), 'warn');
        })
        .join('') +
      '</span>'
    );
  }

  /** "To verify", or who decided what and when. Refused photos were retaken: nothing to do. */
  function reviewLine(row) {
    if (row.review_decision) {
      return (
        '<p class="verif__selfie-review">' +
        ui.pill(row.review_label || row.review_decision, REVIEW[row.review_decision] || 'info') +
        '<span class="verif__selfie-meta">' +
        escape(
          [row.reviewed_by, row.reviewed_at ? ui.dateTime(row.reviewed_at) : '']
            .filter(Boolean)
            .join(' · ')
        ) +
        '</span></p>'
      );
    }
    if (row.needs_review) {
      return '<p class="verif__selfie-review">' + ui.pill('To verify', 'warn') + '</p>';
    }
    return '';
  }

  function selfieCard(row, index) {
    const outcome = OUTCOME[row.outcome] || { label: row.outcome_label || row.outcome, tone: '' };
    const src = row.thumbnail_url || row.photo_url;
    const shot = src
      ? '<img src="' + escape(api.mediaUrl(src)) + '" alt="Proof photo" loading="lazy" />'
      : '<span class="verif__selfie-blank">Photo not kept</span>';
    const stamp = row.is_selfie ? 'Selfie' : 'Incomplete';
    return (
      '<li class="verif__selfie">' +
      '<button class="verif__selfie-shot" type="button" data-selfie-photo="' +
      index +
      '" aria-label="Analyse this photo with AI"' +
      (row.photo_url ? '' : ' disabled') +
      '>' +
      shot +
      '<span class="verif__selfie-stamp">' +
      stamp +
      '</span></button>' +
      '<div class="verif__selfie-body">' +
      '<strong>' +
      escape(row.mait_name || 'Unknown Mait') +
      '</strong>' +
      '<span class="verif__selfie-meta">' +
      escape([row.mait_code, row.mpp_name || row.mpp_code].filter(Boolean).join(' · ') || '—') +
      '</span>' +
      '<span class="verif__selfie-meta">' +
      escape((row.owner_name ? row.owner_name + ' · ' : '') + ui.dateTime(row.created_at)) +
      '</span>' +
      missingChips(row.missing) +
      (row.explanation ? '<p class="verif__selfie-why">' + escape(row.explanation) + '</p>' : '') +
      reviewLine(row) +
      '<div class="verif__selfie-foot">' +
      ui.pill(outcome.label, outcome.tone) +
      (row.has_evidence
        ? '<button class="btn ' +
          (row.needs_review ? 'btn--primary' : 'btn--soft') +
          ' btn--sm" type="button" data-detail="' +
          row.event_id +
          '">' +
          (row.needs_review ? 'Verify' : 'Open evidence') +
          '</button>'
        : '<span class="verif__selfie-meta">Event #' + row.event_id + '</span>') +
      '</div>' +
      '</div>' +
      '</li>'
    );
  }

  function renderSelfies() {
    const $grid = $('#selfie-grid');
    $('#selfies-count').text(ui.number(selfies.total));
    if (!selfies.rows.length) {
      $grid.html(
        '<li class="verif__selfie-empty">' +
          (selfies.review === 'pending' && !selfies.outcome && !selfies.search
            ? 'Nothing to verify — every flagged photo has been checked.'
            : selfies.outcome || selfies.search || selfies.review
              ? 'No photos match this filter.'
              : 'No selfie or incomplete proof photo has been caught yet.') +
          '</li>'
      );
    } else {
      $grid.html(selfies.rows.map(selfieCard).join(''));
      $grid.find('img').one('error', function () {
        $(this).replaceWith('<span class="verif__selfie-blank">Photo not found</span>');
      });
    }
    $('#selfies-pager').prop('hidden', selfies.rows.length >= selfies.total);
  }

  /** The refused photos on one capture, inside its evidence view. */
  function renderPhotoChecks(rows, checks) {
    if (!rows.length) {
      const ran = checks && checks.photo_gate;
      return (
        '<p class="verif__muted">' +
        (ran
          ? 'No photo on this capture failed the selfie check.'
          : 'No refused photos on file for this capture.') +
        '</p>'
      );
    }
    return (
      '<ul class="verif__selfie-grid">' +
      rows
        .map(function (row) {
          const outcome = OUTCOME[row.outcome] || { label: row.outcome, tone: '' };
          const src = row.thumbnail_url || row.photo_url;
          return (
            '<li class="verif__selfie">' +
            (src
              ? '<button class="verif__selfie-shot" type="button" data-photo="' +
                escape(row.photo_url || src) +
                '"><img src="' +
                escape(api.mediaUrl(src)) +
                '" alt="Refused photo" loading="lazy" />' +
                '<span class="verif__selfie-stamp">' +
                (row.is_selfie ? 'Selfie' : 'Incomplete') +
                '</span></button>'
              : '') +
            '<div class="verif__selfie-body">' +
            '<span class="verif__selfie-meta">' +
            escape(ui.dateTime(row.created_at)) +
            '</span>' +
            missingChips(row.missing) +
            '<div class="verif__selfie-foot">' +
            ui.pill(outcome.label, outcome.tone) +
            '</div></div></li>'
          );
        })
        .join('') +
      '</ul>'
    );
  }

  function wireSelfies() {
    $('#open-selfies').on('click', function () {
      const el = document.getElementById('selfies');
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });
    // One chip at a time: a review state (To verify / Verified) or an outcome, or All.
    $('[data-chips="selfie"]').on('click', '.chip', function () {
      $('[data-chips="selfie"] .chip').removeClass('is-active').attr('aria-pressed', 'false');
      $(this).addClass('is-active').attr('aria-pressed', 'true');
      selfies.outcome = $(this).data('selfie-outcome') || '';
      selfies.review = $(this).data('selfie-review') || '';
      loadSelfies(true);
    });
    $('#selfie-search').on('input', function () {
      const value = $(this).val().trim();
      clearTimeout(selfies.timer);
      selfies.timer = setTimeout(function () {
        selfies.search = value;
        loadSelfies(true);
      }, 300);
    });
    $('#selfies-more').on('click', function () {
      loadSelfies(false);
    });
    $('#selfie-grid').on('click', '[data-detail]', function () {
      openDetail($(this).data('detail'));
    });
    // A refused photo opens the AI analysis over it: the face mesh, the measurements, and
    // the verdict recorded when the Mait uploaded it (assets/js/ai-scan/).
    $('#selfie-grid').on('click', '[data-selfie-photo]', function () {
      const row = selfies.rows[$(this).data('selfie-photo')];
      if (!row || !row.photo_url) {
        return;
      }
      MaitAI.aiScan.openStored(row, {
        onEvidence: row.has_evidence
          ? function () {
              openDetail(row.event_id);
            }
          : null,
      });
    });
    $('#scan-camera').on('click', function () {
      MaitAI.aiScan.openCamera();
    });
    $('#scan-upload').on('click', function () {
      MaitAI.aiScan.openPicker();
    });
  }

  $(function () {
    // Same boot as every other portal page: bounce to login without a session, then render the
    // sidebar/topbar (and wire the Log out button) before fetching. Without `mount()` the page
    // came up with no shell at all, which is half of what "something went wrong" was.
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();
    wire();
    wireDupes();
    wireSelfies();
    loadSummary();
    loadList(true);
    loadSelfies(true);
  });
})(window.MaitAI, jQuery);
