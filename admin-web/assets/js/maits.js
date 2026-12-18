/**
 * Maits (W7).
 *
 * The roster as SAP has it, activated or not. Maits arriving with no mobile number cannot
 * sign in, so this screen is mostly a backlog: its job is to make the size of that backlog
 * impossible to miss and to route the operator into the activation queue.
 *
 * A Mait with no number is shown, not filtered away. They are the work.
 */

(function (MaitAI, $) {
  'use strict';

  const ui = MaitAI.ui;
  const LIMIT = 25;

  const state = {
    offset: 0,
    rows: [],
    needsMobile: false,
    pendingOnly: false,
    deactivatedOnly: false,
  };

  function statusCell(mait) {
    if (!mait.is_active) {
      return ui.pill('Inactive in SAP', null);
    }
    if (mait.needs_mobile) {
      return ui.pill('Needs mobile', 'bad');
    }
    if (!mait.activated) {
      return ui.pill('Not activated', 'warn');
    }
    // Activated, then switched off on the Users screen. Checked after "Not activated" because a
    // deactivated account is by definition one that activated first — `account_active` is null
    // for anyone who never did, and only `false` says the login was turned off.
    if (mait.account_active === false) {
      return ui.pill('Deactivated', 'bad');
    }
    return ui.pill('Active', 'good');
  }

  function row(mait) {
    const cls =
      mait.needs_mobile || mait.account_active === false
        ? ' class="is-blocked"'
        : !mait.activated
          ? ' class="is-waiting"'
          : '';
    return (
      '<tr' +
      cls +
      '>' +
      '<td>' +
      ui.identity(mait.name, null) +
      '</td>' +
      '<td><span class="table__code">' +
      ui.escapeHtml(mait.sahayak_vendor_code) +
      '</span></td>' +
      '<td>' +
      (mait.mpp_count
        ? ui.escapeHtml(mait.mpp_codes.slice(0, 3).join(', ')) +
          (mait.mpp_count > 3
            ? ' <span class="table__sub">+' + (mait.mpp_count - 3) + ' more</span>'
            : '')
        : '<span class="table__sub">None assigned</span>') +
      '</td>' +
      '<td>' +
      (mait.mobile_no ? ui.escapeHtml(mait.mobile_no) : '<span class="table__sub">Not set</span>') +
      '</td>' +
      '<td>' +
      statusCell(mait) +
      '</td>' +
      '<td class="table__action"><button class="btn btn--warn" type="button" data-edit="' +
      ui.escapeHtml(mait.sahayak_vendor_code) +
      '">' +
      '<svg class="btn__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M12 20h9M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z" /></svg>' +
      'Edit</button></td>' +
      '</tr>'
    );
  }

  function query() {
    const params = { limit: LIMIT, offset: state.offset };
    const search = ($('#search').val() || '').trim();
    if (search) {
      params.search = search;
    }
    if (state.needsMobile) {
      params.needs_mobile = 'true';
    }
    if (state.pendingOnly) {
      params.activated = 'false';
    }
    if (state.deactivatedOnly) {
      params.account_active = 'false';
    }
    return params;
  }

  function load() {
    // Deliberately does not clear the alert region — see the same note on the Assignment
    // screen. "ROHIT KUMAR saved." was being erased by the reload that proved it.
    MaitAI.api
      .maitRoster(query())
      .done(function (page) {
        const summary = page.summary || {};
        const total = summary.total || page.count || 0;
        const stranded = summary.without_mobile || 0;
        const activated = summary.activated || 0;
        state.rows = page.results || [];
        $('#mait-count').text(ui.number(total));

        // Three states, three cards, one shown at a time. The backlog is this screen's whole
        // subject, so an empty one is news rather than nothing: yellow when Maits are stranded,
        // green when none are, and neither when SAP has not been uploaded at all — that is a
        // different problem, fixed on a different screen.
        $('#backlog').prop('hidden', !(total && stranded));
        $('#all-clear').prop('hidden', !(total && !stranded));
        $('#roster-empty').prop('hidden', Boolean(total));

        // Worded to scale. "1,099 of 1,183" is a rollout problem; "One Mait" is a phone call,
        // and dressing the second up as the first spends the alarm on nothing.
        if (total && stranded) {
          const percent = Math.round((stranded / total) * 100);
          $('#backlog-title').text(
            stranded === 1
              ? 'One Mait has no mobile number'
              : ui.number(stranded) +
                  ' of ' +
                  ui.number(total) +
                  ' Maits (' +
                  percent +
                  '%) have no mobile number'
          );
        }

        // What is left once nobody is stranded: signing in is possible for everyone, and the
        // remainder is waiting on the Maits themselves rather than on the office.
        if (total && !stranded) {
          const waiting = total - activated;
          $('#all-clear-body').text(
            'All ' +
              ui.number(total) +
              ' can sign in. ' +
              (waiting === 0
                ? 'Every one of them has activated.'
                : waiting === 1
                  ? 'One has not opened the app yet.'
                  : ui.number(waiting) + ' have not opened the app yet.')
          );
        }

        ui.rows($('#rows'), state.rows, row, 'No Maits match these filters.', 6);
        ui.pager(
          $('#pager'),
          { count: page.count, limit: LIMIT, offset: state.offset },
          function (offset) {
            state.offset = offset;
            load();
          }
        );
      })
      .fail(function (problem) {
        MaitAI.shell.alert(problem.detail);
        ui.rows($('#rows'), [], row, 'Could not load the roster.', 6);
      });
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();
    // Same editor the Assignment screen opens, so a row is corrected the same way wherever
    // the operator happens to be standing.
    MaitAI.maitEditor.mount('#mait-editor', function (saved) {
      MaitAI.shell.alert(saved.name + ' saved.', 'good');
      load();
    });
    // Arrived from the Failed OTPs card: the numbers there are masked, and the Maits who never
    // got past the OTP are the ones this roster can do something about. Same reason as the
    // other two deep links for switching the chip on rather than filtering silently.
    if (MaitAI.shell.param('filter') === 'not-activated') {
      state.pendingOnly = true;
      $('#filter-pending').addClass('is-active').attr('aria-pressed', 'true');
    }

    load();

    // Delegated: the table is rebuilt on every load and pager click.
    $('#rows').on('click', '[data-edit]', function () {
      MaitAI.shell.clearAlert();
      const code = String($(this).data('edit'));
      MaitAI.maitEditor.open(
        state.rows.filter(function (mait) {
          return mait.sahayak_vendor_code === code;
        })[0]
      );
    });

    // The roster with each Mait's MPPs as Excel, narrowed by the same filters the table shows.
    $('#export-maits').on('click', function () {
      const $button = $(this);
      const label = $button.text();
      const filters = query();
      delete filters.limit;
      delete filters.offset;
      MaitAI.shell.clearAlert();
      $button.prop('disabled', true).text('Preparing Excel…');
      MaitAI.api
        .maitRosterExport(filters)
        .then(function () {
          MaitAI.shell.alert('Maits with mapped MPPs downloaded.', 'good');
        })
        .catch(function () {
          MaitAI.shell.alert('The export could not be prepared. Try again.');
        })
        .finally(function () {
          $button.prop('disabled', false).text(label);
        });
    });

    let debounce = null;
    $('#search').on('input', function () {
      window.clearTimeout(debounce);
      debounce = window.setTimeout(function () {
        state.offset = 0;
        MaitAI.shell.clearAlert();
        load();
      }, 350);
    });

    $('#filter-needs-mobile').on('click', function () {
      state.needsMobile = !state.needsMobile;
      state.offset = 0;
      $(this)
        .toggleClass('is-active', state.needsMobile)
        .attr('aria-pressed', String(state.needsMobile));
      load();
    });

    $('#filter-pending').on('click', function () {
      state.pendingOnly = !state.pendingOnly;
      state.offset = 0;
      $(this)
        .toggleClass('is-active', state.pendingOnly)
        .attr('aria-pressed', String(state.pendingOnly));
      load();
    });

    $('#filter-deactivated').on('click', function () {
      state.deactivatedOnly = !state.deactivatedOnly;
      state.offset = 0;
      $(this)
        .toggleClass('is-active', state.deactivatedOnly)
        .attr('aria-pressed', String(state.deactivatedOnly));
      load();
    });
  });
})(window.MaitAI, jQuery);
