/**
 * AI service requests (phase 2, office view).
 *
 * The one screen that answers "what has the CRM desk sent to the field, and to whom". Every
 * row is a request a desk agent raised for a member; the Mait who covers her MPP acts on it in
 * the field app. The list is for triage — member, MPP, the Mait it went to, priority, state —
 * and the aside beside it carries the whole of one request, including the message the desk
 * left (which the Mait reads in Hindi on their handset).
 *
 * Read-only: the desk raises these in the KSTS ticket system, and a Mait closes one by doing
 * the insemination. The portal only shows them, so there is no write path on this page.
 */

(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;
  const LIMIT = 25;

  const state = { offset: 0, count: 0 };
  // The current page, by id, so selecting a row draws its card without another request.
  const byId = {};
  let selectedId = null;

  const STATUS_TONE = {
    pending: 'warn',
    acknowledged: 'info',
    in_progress: 'info',
    completed: 'good',
    cancelled: 'bad',
    expired: 'bad',
  };

  const PRIORITY_TONE = { urgent: 'bad', high: 'warn', normal: 'info', low: null };
  const PRIORITY_LABEL = { urgent: 'Urgent', high: 'High', normal: 'Normal', low: 'Low' };

  const REASON_LABEL = {
    heat: 'Cattle in heat — AI service',
    repeat: 'Repeat breeding',
    follow_up: 'Follow-up visit',
    other: 'Other',
  };

  const SOURCE_LABEL = {
    crm_ticket: 'CRM ticket system',
    portal: 'Admin portal',
    other: 'Other',
  };

  function debounce(fn, wait) {
    let timer = null;
    return function () {
      const args = arguments;
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        fn.apply(null, args);
      }, wait);
    };
  }

  function priorityPill(priority) {
    return ui.pill(PRIORITY_LABEL[priority] || priority || '—', PRIORITY_TONE[priority]);
  }

  function statusPill(request) {
    return ui.pill(request.status_display || request.status || '—', STATUS_TONE[request.status]);
  }

  // --- the list ------------------------------------------------------------------------

  function row(request) {
    byId[request.id] = request;
    const selected = request.id === selectedId ? ' is-selected' : '';
    return (
      '<tr class="sr-row' +
      selected +
      '" data-id="' +
      request.id +
      '" tabindex="0" role="button" aria-label="Open request ' +
      request.id +
      '">' +
      '<td class="sr-cell-id">#' +
      request.id +
      '</td>' +
      '<td>' +
      ui.identity(request.member_name, request.member_code) +
      '</td>' +
      '<td>' +
      ui.identity(request.mpp_name, request.mpp_code) +
      '</td>' +
      '<td>' +
      (request.mait_name
        ? ui.identity(request.mait_name, request.mait_code)
        : '<span class="sr-unassigned">Unassigned</span>') +
      '</td>' +
      '<td>' +
      priorityPill(request.priority) +
      '</td>' +
      '<td>' +
      statusPill(request) +
      '</td>' +
      '<td class="sr-cell-time">' +
      ui.escapeHtml(ui.dateTime(request.created_at)) +
      '</td>' +
      '</tr>'
    );
  }

  function query() {
    const params = { limit: LIMIT, offset: state.offset };
    const search = $('#search').val().trim();
    const mpp = $('#filter-mpp').val();
    const status = $('#filter-status').val();
    const priority = $('#filter-priority').val();
    if (search) {
      params.search = search;
    }
    if (mpp) {
      params.mpp_code = mpp;
    }
    if (status) {
      params.status = status;
    }
    if (priority) {
      params.priority = priority;
    }
    return params;
  }

  function load() {
    MaitAI.shell.clearAlert();
    MaitAI.api
      .serviceRequests(query())
      .done(function (page) {
        state.count = page.count;
        $('#request-count').text(ui.number(page.count) + ' requests');
        $('#sr-note').text(
          ui.number(page.count) + ' matching · showing ' + (page.results || []).length
        );
        ui.rows($('#rows'), page.results, row, 'No requests match these filters.', 7);
        ui.pager(
          $('#pager'),
          { count: page.count, limit: LIMIT, offset: state.offset },
          function (offset) {
            state.offset = offset;
            load();
          }
        );
        // Keep an open modal in step with the reloaded list: if its request is still on the page,
        // re-draw it in place. Only when the modal is open — a reload must never pop it up.
        if (selectedId && byId[selectedId] && modal && modal.open) {
          renderDetail(byId[selectedId]);
        }
      })
      .fail(function (problem) {
        MaitAI.shell.alert(problem.detail);
        ui.rows($('#rows'), [], row, 'Could not load requests.', 7);
      });
  }

  /**
   * The status totals in the strip, independent of the current filter, so the figures always
   * read the true backlog rather than the filtered view. Four cheap `limit=1` counts — the
   * body is thrown away, only `count` is used. Best effort; a figure that fails stays a dash.
   */
  function loadStats() {
    const fill = function (id, params) {
      MaitAI.api.serviceRequests($.extend({ limit: 1 }, params)).done(function (page) {
        $(id).text(ui.number(page.count));
      });
    };
    fill('#stat-total', {});
    fill('#stat-pending', { status: 'pending' });
    fill('#stat-acknowledged', { status: 'acknowledged' });
    fill('#stat-completed', { status: 'completed' });
  }

  // --- the detail aside ----------------------------------------------------------------

  function field(label, value, opts) {
    const o = opts || {};
    const shown = value === undefined || value === null || value === '' ? '—' : value;
    return (
      '<div class="sr-field' +
      (o.wide ? ' sr-field--wide' : '') +
      '">' +
      '<dt class="sr-field__label">' +
      ui.escapeHtml(label) +
      '</dt>' +
      '<dd class="sr-field__value' +
      (o.strong ? ' sr-field__value--strong' : '') +
      '">' +
      (o.html ? shown : ui.escapeHtml(shown)) +
      '</dd>' +
      '</div>'
    );
  }

  function timelineStep(label, iso, done) {
    return (
      '<li class="sr-step' +
      (done ? ' sr-step--done' : '') +
      '"><span class="sr-step__dot" aria-hidden="true"></span>' +
      '<span class="sr-step__label">' +
      ui.escapeHtml(label) +
      '</span><span class="sr-step__time">' +
      ui.escapeHtml(iso ? ui.dateTime(iso) : '—') +
      '</span></li>'
    );
  }

  // A glyph per section, so each card header is an icon + label pair rather than bare text.
  const SECTION_ICON = {
    message: 'M4 5h16v11H7l-3 3zM8 9.5h8M8 12.5h5',
    member: 'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M3 20a6.5 6.5 0 0 1 12 0',
    mait: 'M12 2 4 6v6c0 4.2 3.4 7.3 8 8 4.6-.7 8-3.8 8-8V6zM9 12l2 2 4-4',
    request: 'M6 3h9l5 5v13H6zM14 3v6h6M9 13h7M9 17h5',
    source:
      'M3 12h3M10 12h4M18 12h3M4.5 12a1.6 1.6 0 1 0 0 .01M12 12a1.6 1.6 0 1 0 0 .01M19.5 12a1.6 1.6 0 1 0 0 .01',
    progress: 'M4 5h16v16H4zM4 9h16M8 3v4M16 3v4M9.5 14.5l2 2 3.5-4',
  };

  function sectionTitle(label, iconKey) {
    return (
      '<p class="sr-section__title"><span class="sr-section__icon" aria-hidden="true">' +
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
      'stroke-linecap="round" stroke-linejoin="round"><path d="' +
      (SECTION_ICON[iconKey] || '') +
      '" /></svg></span>' +
      ui.escapeHtml(label) +
      '</p>'
    );
  }

  function renderDetail(request) {
    selectedId = request.id;
    $('.sr-row').removeClass('is-selected');
    $('.sr-row[data-id="' + request.id + '"]').addClass('is-selected');

    const maitBlock = request.mait_name
      ? '<dl class="sr-fields">' +
        field('Name', request.mait_name, { strong: true }) +
        field('Sahayak code', request.mait_code) +
        field('Mobile', request.mait_mobile) +
        '</dl>'
      : '<p class="sr-note sr-note--warn">No Mait is mapped to this MPP yet, so no handset has ' +
        'picked it up. Map a Mait on the Assignment screen and it will appear on their app.</p>';

    const tone = STATUS_TONE[request.status] || 'info';
    const html =
      // A colour-toned banner, not a plain white header: the card leads with the request's state
      // in its own colour, the same visual language the list's status pills use.
      '<div class="sr-banner sr-banner--' +
      tone +
      '">' +
      '<div class="sr-banner__top">' +
      '<p class="sr-detail__eyebrow">AI service request</p>' +
      statusPill(request) +
      '</div>' +
      '<div class="sr-banner__row">' +
      '<h3 class="sr-detail__id">#' +
      request.id +
      '</h3>' +
      priorityPill(request.priority) +
      '</div>' +
      '</div>' +
      // The message the desk left — the whole point of the card, so it leads.
      '<section class="sr-section sr-message">' +
      sectionTitle('Message from the desk', 'message') +
      '<p class="sr-message__body">' +
      ui.escapeHtml(request.note || 'No message was left.') +
      '</p>' +
      '</section>' +
      // Member
      '<section class="sr-section">' +
      sectionTitle('Member', 'member') +
      '<dl class="sr-fields">' +
      field('Name', request.member_name, { strong: true }) +
      field('Member code', request.member_code) +
      field('Mobile', request.member_mobile) +
      field('MPP', (request.mpp_name || '—') + ' (' + (request.mpp_code || '—') + ')', {
        wide: true,
      }) +
      '</dl>' +
      '</section>' +
      // Mait — to whom it went
      '<section class="sr-section">' +
      sectionTitle('Sent to Mait', 'mait') +
      maitBlock +
      '</section>' +
      // Request facts
      '<section class="sr-section">' +
      sectionTitle('Request', 'request') +
      '<dl class="sr-fields">' +
      field('Reason', REASON_LABEL[request.reason] || request.reason_display || request.reason) +
      field('Priority', priorityPill(request.priority), { html: true }) +
      field('Caller', request.caller_name) +
      field('Caller mobile', request.caller_mobile) +
      '</dl>' +
      '</section>' +
      // Where it came from
      '<section class="sr-section">' +
      sectionTitle('Raised by', 'source') +
      '<dl class="sr-fields">' +
      field('Agent', request.created_by_name) +
      field('Source', SOURCE_LABEL[request.source] || request.source) +
      field('Ticket', request.external_ref) +
      '</dl>' +
      '</section>' +
      // Lifecycle
      '<section class="sr-section">' +
      sectionTitle('Progress', 'progress') +
      '<ol class="sr-timeline">' +
      timelineStep('Raised', request.created_at, true) +
      timelineStep('Acknowledged', request.acknowledged_at, !!request.acknowledged_at) +
      timelineStep('Completed', request.completed_at, !!request.completed_at) +
      '</ol>' +
      (request.cancelled_reason
        ? '<p class="sr-note sr-note--bad">Cancelled: ' +
          ui.escapeHtml(request.cancelled_reason) +
          '</p>'
        : '') +
      '</section>';

    $('#sr-modal-title').text('Request #' + request.id);
    $('#sr-detail-body').html(html);
  }

  const modal = document.getElementById('sr-modal');

  /** Draw the request into the modal and raise it. */
  function openDetail(request) {
    renderDetail(request);
    if (modal && !modal.open) {
      modal.showModal();
    }
  }

  function closeDetail() {
    if (modal && modal.open) {
      modal.close();
    }
  }

  // --- wiring --------------------------------------------------------------------------

  function loadMppOptions() {
    MaitAI.api.mpps({ limit: 200 }).done(function (page) {
      const options = (page.results || []).map(function (mpp) {
        return (
          '<option value="' +
          ui.escapeHtml(mpp.mpp_code) +
          '">' +
          ui.escapeHtml(mpp.mpp_name) +
          '</option>'
        );
      });
      $('#filter-mpp').append(options.join(''));
    });
  }

  function reload() {
    state.offset = 0;
    load();
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();
    loadMppOptions();
    loadStats();

    // Arrived with a status in the URL (e.g. a link to the pending queue): set the control
    // rather than filtering behind it, so an operator can see and widen it.
    const status = MaitAI.shell.param('status');
    if (status) {
      $('#filter-status').val(status);
    }

    $('#search').on('input', debounce(reload, 300));
    $('#filter-mpp, #filter-status, #filter-priority').on('change', reload);

    // The stat tiles double as quick status filters.
    $('#sr-stats').on('click', '.sr-stat', function () {
      const value = $(this).data('status') || '';
      $('.sr-stat').removeClass('is-active');
      $(this).addClass('is-active');
      $('#filter-status').val(value);
      reload();
    });

    // Row → open the modal. Click or keyboard (the row is a button).
    $('#rows').on('click keydown', '.sr-row', function (event) {
      if (event.type === 'keydown' && event.key !== 'Enter' && event.key !== ' ') {
        return;
      }
      event.preventDefault();
      const id = Number($(this).data('id'));
      if (byId[id]) {
        openDetail(byId[id]);
      }
    });

    // Close the modal: the × button, or a click on the backdrop (outside the card).
    $('#sr-modal-close').on('click', closeDetail);
    if (modal) {
      modal.addEventListener('click', function (event) {
        if (event.target === modal) {
          closeDetail();
        }
      });
    }

    $('#refresh').on('click', function () {
      loadStats();
      load();
    });

    load();
  });
})(window.MaitAI, jQuery);
