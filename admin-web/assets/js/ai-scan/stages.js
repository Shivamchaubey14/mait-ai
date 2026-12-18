/**
 * The verification stages and the progress bar, driven only by real events.
 *
 * A stage moves when the work it names has actually happened — the engine loaded, the face was
 * found, the server answered — never on a timer. Progress is the weighted share of stages that
 * are resolved, so it cannot read 100% before the last answer is in.
 *
 * States: pending · processing · done · warn · failed · skipped · info. Each carries a text
 * label as well as a colour, so nothing depends on colour alone.
 */

(function (MaitAI) {
  'use strict';

  const RESOLVED = { done: true, warn: true, failed: true, skipped: true, info: true };
  const STATE_LABEL = {
    pending: 'Waiting',
    processing: 'In progress',
    done: 'Done',
    warn: 'Check',
    failed: 'Failed',
    skipped: 'Skipped',
    info: 'Not verified',
  };

  function create($list, $bar, $percent, $status) {
    let stages = [];

    function render() {
      $list.html(
        stages
          .map(function (s) {
            return (
              '<li class="aiscan-stage is-' +
              s.state +
              '">' +
              '<span class="aiscan-stage__mark" aria-hidden="true"></span>' +
              '<span class="aiscan-stage__text"><strong>' +
              MaitAI.ui.escapeHtml(s.label) +
              '</strong>' +
              (s.detail
                ? '<span class="aiscan-stage__detail">' + MaitAI.ui.escapeHtml(s.detail) + '</span>'
                : '') +
              '</span>' +
              '<span class="aiscan-stage__state">' +
              STATE_LABEL[s.state] +
              '</span>' +
              '</li>'
            );
          })
          .join('')
      );
      const total = stages.reduce(function (sum, s) {
        return sum + s.weight;
      }, 0);
      const done = stages.reduce(function (sum, s) {
        return sum + (RESOLVED[s.state] ? s.weight : 0);
      }, 0);
      const pct = total ? Math.floor((done / total) * 100) : 0;
      $bar
        .attr('aria-valuenow', pct)
        .find('span')
        .css('width', pct + '%');
      $percent.text(pct + '%');
    }

    function define(list) {
      stages = list.map(function (s) {
        return { id: s.id, label: s.label, weight: s.weight || 1, state: 'pending', detail: '' };
      });
      render();
    }

    function set(id, state, detail, message) {
      const stage = stages.find(function (s) {
        return s.id === id;
      });
      if (!stage) {
        return;
      }
      stage.state = state;
      if (detail !== undefined) {
        stage.detail = detail;
      }
      if (message) {
        $status.text(message);
      }
      render();
    }

    function get(id) {
      return stages.find(function (s) {
        return s.id === id;
      });
    }

    return { define: define, set: set, get: get };
  }

  MaitAI.ScanStages = { create: create };
})(window.MaitAI);
