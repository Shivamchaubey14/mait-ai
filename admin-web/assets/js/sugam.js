/**
 * Download SUGAM Format.
 *
 * One control — a date range — and one action: stream the dairy's SUGAM demand workbook for it.
 * There is no preview table the way Reports has one, because the file is not a query an operator
 * narrows row by row; it is a fixed-format demand the office keys straight into its own system,
 * and its shape (eligible first, the window's last day as the demand date) is decided by the
 * endpoint, not chosen here.
 *
 * The streaming-to-a-file dance lives in `api.download`; what stays here is the wording of the
 * failure and the one rule the screen owns — the *To* date is the demand date, so a range left
 * without one is raised under today.
 */

(function (MaitAI, $) {
  'use strict';

  /** Today as the `yyyy-mm-dd` a `<input type="date">` holds, in the operator's own timezone. */
  function today() {
    const now = new Date();
    const month = String(now.getMonth() + 1).padStart(2, '0');
    const day = String(now.getDate()).padStart(2, '0');
    return now.getFullYear() + '-' + month + '-' + day;
  }

  /**
   * The range, as the endpoint's query parameters.
   *
   * The *To* date is the demand date, so it is never left empty: a range without an end is a
   * demand raised today, which is what the field defaults to and what this falls back to if it
   * has been cleared. *From* may be blank — that means every event on record up to the end.
   */
  function params() {
    const query = {};
    const from = $('#date-from').val();
    const to = $('#date-to').val() || today();
    if (from) {
      query.date_from = from;
    }
    query.date_to = to;
    return query;
  }

  /** From must not sit after To — the range would be empty and the file silently so. */
  function invalid(query) {
    if (query.date_from && query.date_from > query.date_to) {
      return 'The From date is after the To date. Widen the range.';
    }
    return null;
  }

  /** Put the bar back to a clean, hidden, ready-to-run state before a run. */
  function resetBar() {
    $('#sugam-bar').addClass('is-indeterminate').removeClass('is-done is-error');
    $('#sugam-fill').css('width', '0%');
    $('#sugam-status').text('Preparing the workbook…');
  }

  /**
   * Move the fill to a fraction, or — when the length is not known yet (no Content-Length, or
   * a gzipped stream) — back to the travelling indeterminate stripe rather than a guessed width
   * that would jump the moment the real total arrives.
   */
  function setFraction(fraction) {
    const $bar = $('#sugam-bar');
    if (fraction === null || fraction === undefined) {
      $bar.addClass('is-indeterminate');
      $('#sugam-fill').css('width', '30%');
      return;
    }
    $bar.removeClass('is-indeterminate');
    $('#sugam-fill').css('width', Math.round(fraction * 100) + '%');
  }

  /**
   * One step of the download, reflected on the bar, the status line and the button's own label.
   *
   * The SUGAM workbook is built in full on the server before a byte is sent, so the first phase
   * is honestly "working, length unknown" — an indeterminate stripe — and only once the file
   * starts arriving does the bar become a percentage.
   */
  function onProgress(progress) {
    if (progress.phase === 'preparing') {
      $('#sugam-bar').addClass('is-indeterminate');
      $('#sugam-status').text('Preparing the workbook…');
      $('#download-label').text('Preparing…');
      return;
    }
    if (progress.phase === 'receiving') {
      setFraction(progress.fraction);
      if (progress.fraction === null || progress.fraction === undefined) {
        $('#sugam-status').text('Downloading…');
        $('#download-label').text('Downloading…');
      } else {
        const pct = Math.round(progress.fraction * 100);
        $('#sugam-status').text('Downloading… ' + pct + '%');
        $('#download-label').text(pct + '%');
      }
    }
  }

  function download() {
    MaitAI.shell.clearAlert();
    const query = params();

    const problem = invalid(query);
    if (problem) {
      MaitAI.shell.alert(problem);
      return;
    }

    resetBar();
    $('#sugam-progress').prop('hidden', false);
    $('#download').prop('disabled', true);
    $('#download-label').text('Preparing…');

    MaitAI.api
      .download('/reports/sugam/?' + $.param(query), 'sugam-' + query.date_to + '.xlsx', onProgress)
      .then(function () {
        // The file has been handed to the browser's download. The bar fills and holds — the
        // screen's quiet confirmation beside the saved file.
        $('#sugam-bar').removeClass('is-indeterminate is-error').addClass('is-done');
        $('#sugam-fill').css('width', '100%');
        $('#sugam-status').text('Saved to your downloads.');
      })
      .catch(function () {
        $('#sugam-bar').removeClass('is-indeterminate is-done').addClass('is-error');
        $('#sugam-fill').css('width', '100%');
        $('#sugam-status').text('Could not produce the file.');
        MaitAI.shell.alert('The SUGAM file could not be produced. Try a narrower date range.');
      })
      .finally(function () {
        $('#download').prop('disabled', false);
        $('#download-label').text('Download SUGAM');
      });
  }

  $(function () {
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();

    // The last date defaults to today — the demand date an operator reaches for — so the file is
    // one date pick away and a single-day demand needs no typing at all.
    $('#date-to').val(today());

    $('#sugam-form').on('submit', function (event) {
      event.preventDefault();
      download();
    });
  });
})(window.MaitAI, jQuery);
