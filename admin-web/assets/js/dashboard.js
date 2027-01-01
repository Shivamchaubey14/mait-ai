/**
 * Admin dashboard (W2, SRS §6.7).
 *
 * Reads pre-aggregated endpoints only. Never ask the API to compute over raw events from
 * here — the §7 target is a P95 under 400ms, and the aggregation tables exist for this page.
 *
 * Every number renders through the same path whether it is 418,772 or zero. A dashboard that
 * only looks right once there is data is a dashboard nobody trusts on day one.
 *
 * **It keeps itself current.** This screen is left open — on the operations desk all morning,
 * and at the plant on a wall — while the work it describes is happening on handsets in the
 * field. So it re-reads itself every half minute and moves what changed: the figures turn to
 * their new values and the bars grow to their new heights, in place, with no reload and
 * nothing lost from under the operator's pointer. live.js runs the loop; everything below
 * decides what a change looks like.
 */

(function ($, MaitAI) {
  'use strict';

  const api = MaitAI.api;

  /** Run work when the browser is idle, so a background warm-up never competes with first paint.
   *  Falls back to a short timeout where `requestIdleCallback` is not available (Safari). */
  function whenIdle(fn) {
    if (typeof window.requestIdleCallback === 'function') {
      window.requestIdleCallback(fn, { timeout: 2000 });
    } else {
      window.setTimeout(fn, 400);
    }
  }

  // ------------------------------------------------------------------------------------
  // Formatting
  // ------------------------------------------------------------------------------------
  function count(value) {
    return typeof value === 'number' ? value.toLocaleString('en-IN') : '—';
  }

  /**
   * A figure, moved to its value the way a clock moves to a time.
   *
   * `MaitAI.ui.roll` does the work and its own docstring says why. What belongs here is
   * why the tiles are handed an already-formatted string rather than a number: these five
   * do not all hold the same kind of figure — four are counts and one is a percentage to
   * one decimal — and null is an em dash on every one of them rather than a zero.
   *
   * It moves only what changed, which is the whole reason it can be called on every beat.
   * The range control reloads the summary along with the trend, so without that a look at
   * a different fortnight would set every figure on the screen going, announcing a change
   * that had not happened. A dashboard that cries wolf about its own numbers is one people
   * stop reading.
   */
  function roll(selector, text) {
    MaitAI.ui.roll($('[data-kpi="' + selector + '"]'), text);
  }

  function delta(percent, comparedTo) {
    if (typeof percent !== 'number') {
      return '';
    }
    const up = percent >= 0;
    return {
      text: (up ? '+' : '−') + Math.abs(percent).toFixed(0) + '% ' + comparedTo,
      // The tile's own foot tones (portal.css), not a pair of names only this page knows:
      // the cards are the shared stat tile, so the colour on them is the shared one.
      className: up ? 'tile__foot--good' : 'tile__foot--bad',
    };
  }

  function setFoot(selector, value) {
    const $el = $('[data-kpi="' + selector + '"]').removeClass('tile__foot--good tile__foot--bad');
    if (!value) {
      $el.text('');
    } else if (typeof value === 'string') {
      $el.text(value);
    } else {
      $el.text(value.text).addClass(value.className);
    }
  }

  function showError(problem) {
    $('#alert-region').html(
      $('<div class="alert alert--error"></div>').text(MaitAI.api.problemToLines(problem)[0])
    );
  }

  // ------------------------------------------------------------------------------------
  // Rendering
  // ------------------------------------------------------------------------------------
  function renderSummary(data) {
    roll('today', count(data.today));
    setFoot('today-foot', delta(data.today_delta_percent, 'on yesterday'));

    roll('week', count(data.this_week));
    setFoot('week-foot', data.week_target ? 'Target ' + count(data.week_target) : '');

    roll('month', count(data.this_month));
    setFoot(
      'month-foot',
      data.highest_month ? 'All-time high ' + count(data.highest_month.value) : ''
    );

    roll('lifetime', count(data.lifetime));
    setFoot('lifetime-foot', data.since ? 'Since ' + data.since : '');

    renderRate(data.pregnancy || {});
  }

  /**
   * Conception rate.
   *
   * Null and zero are different answers. 0.0% is a platform whose inseminations are failing;
   * no rate at all is a platform whose first checks are not due yet — ninety days after the
   * straw — and rendering the two the same way raises a false alarm on a portal in its first
   * quarter. So an em dash and a line saying why, rather than a red zero.
   */
  function renderRate(pregnancy) {
    const percent = pregnancy.conception_rate;
    const known = typeof percent === 'number';

    // Rolled like the others, but formatted here: this one is a percentage to one decimal,
    // and an unknown rate still has to come out as an em dash rather than as a zero.
    roll('rate', known ? percent.toFixed(1) + '%' : '—');
    setFoot(
      'rate-foot',
      known
        ? count(pregnancy.conceived) + ' of ' + count(pregnancy.decided) + ' settled'
        : 'No insemination has an answer yet'
    );
  }

  // Breathing room between a day's point and the readout describing it.
  const TIP_GAP = 12;

  /**
   * The reading for one day, in the order the legend lists it.
   *
   * One function so the tooltip, the accessible name and any future export cannot drift into
   * describing the same bar differently.
   */
  function dayHeading(day) {
    return day.short_label ? day.short_label + ', ' + day.label : day.label;
  }

  function daySummary(day) {
    return (
      dayHeading(day) +
      ': ' +
      count(day.completed || 0) +
      ' completed, ' +
      count(day.pending || 0) +
      ' pending payment'
    );
  }

  /** A day's total AI events — the quantity shown under its label on the axis. */
  function dayQty(day) {
    return (day.completed || 0) + (day.pending || 0);
  }

  /** Whether any day in the range carries a pending/incomplete payment — the yellow line is
   *  drawn only when it has something to say. */
  function hasPending(series) {
    return series.some(function (d) {
      return (d.pending || 0) > 0;
    });
  }

  /**
   * Hover readout.
   *
   * The bars carried a `title` attribute, which is the browser's tooltip: a second of delay
   * before it appears, no styling, and — the reason it was never actually usable here — it
   * only fires over the bar itself. A quiet day is a two-pixel sliver, and the days worth
   * asking about are exactly the ones too short to hit with a pointer.
   *
   * So the whole column is the target, it reads both series at once rather than whichever
   * one the pointer happened to land on, and it answers to keyboard focus as well.
   */
  // ------------------------------------------------------------------------------------
  // The line chart's geometry
  // ------------------------------------------------------------------------------------
  /**
   * The panel draws two lines — completed and pending — in an SVG whose own coordinate space is
   * 0..100 on both axes (`viewBox="0 0 100 100"`, `preserveAspectRatio="none"`), so a point is
   * placed as a percentage and the browser stretches it to the panel. The strokes keep a fixed
   * width through that stretch (`vector-effect: non-scaling-stroke`, in the CSS), which is the
   * whole reason this needs no charting library.
   */
  const TOP_PAD = 8; // percent of headroom above the tallest point, so the peak is not flush
  // Headroom *below* the lowest point. Without it, a run of zero days (a quiet start to the
  // week) lies flat on the axis border where it is invisible, so the line looks like it only
  // begins once the first busy day lifts it off the floor — and the draw-in looks like nothing
  // happens until then. With it, zero sits a little above the axis and the flat days read as a
  // line travelling along the bottom, then rising.
  const BOTTOM_PAD = 10;
  const BASE_Y = 100 - BOTTOM_PAD; // where a value of 0 lands, and where the fill closes to
  const MOVE_MS = 700; // a live change: the points sliding to their new heights
  // The most day-labels the axis will print. The line always spans every day, but a label per
  // day over ninety of them is a wall of overlapping text that drags the panel past the edge of
  // the screen — so beyond this many days the labels thin to an even sample (the first, the
  // last, and a stride between), while every day keeps its invisible hover column.
  const MAX_LABELS = 13;
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /**
   * The data the chart is *currently showing* — read by the tooltip, the cursor dots and the
   * live tween. During an update it holds the frame being drawn, not yet the target, so a
   * readout open over a moving line stays glued to the line rather than to where it is headed.
   */
  const view = { series: [], peak: 1 };

  /** The frame loop of a live update, held so a rebuild or a newer update can cancel it. */
  let tween = null;

  function stopTween() {
    if (tween) {
      cancelAnimationFrame(tween);
      tween = null;
    }
  }

  /** The tallest single value in the range — each line is drawn as a fraction of it. Never 0. */
  function linePeak(series) {
    return Math.max(
      1,
      ...series.map(function (d) {
        return Math.max(d.completed || 0, d.pending || 0);
      })
    );
  }

  function xPct(index, n) {
    return n <= 1 ? 50 : (index / (n - 1)) * 100;
  }

  function yPct(value, peak) {
    // 0 sits on the baseline (BASE_Y, a little above the axis); the peak sits TOP_PAD below the
    // ceiling. The band between is what the values are drawn across.
    return TOP_PAD + (1 - (value || 0) / peak) * (BASE_Y - TOP_PAD);
  }

  /** Put the readout above the taller of the day's two points, clamped inside the plot. */
  function positionTip($plot, $tip, index) {
    const w = $plot.outerWidth();
    const h = $plot.outerHeight();
    const n = view.series.length;
    const day = view.series[index] || {};

    const x = (xPct(index, n) / 100) * w;
    const topPct = Math.min(yPct(day.completed || 0, view.peak), yPct(day.pending || 0, view.peak));
    const pointTop = (topPct / 100) * h;

    const tw = $tip.outerWidth();
    const th = $tip.outerHeight();
    const left = Math.max(0, Math.min(w - tw, x - tw / 2));
    // Above the point, or below it when the point is too near the ceiling to fit a readout.
    let top = pointTop - th - TIP_GAP;
    if (top < 0) {
      top = Math.min(h - th, pointTop + TIP_GAP);
    }
    $tip.css({ left: left + 'px', top: top + 'px', bottom: 'auto' });
  }

  /** Move the cursor — a vertical guide and a dot on each line — onto one day. */
  function placeCursor($plot, index, day) {
    const $cursor = $plot.find('.linechart__cursor');
    $cursor.css('left', xPct(index, view.series.length) + '%').addClass('is-visible');
    $cursor
      .find('.linechart__dot--completed')
      .css('top', yPct(day.completed || 0, view.peak) + '%');
    $cursor.find('.linechart__dot--pending').css('top', yPct(day.pending || 0, view.peak) + '%');
  }

  function showTip($chart, $tip, $col, day) {
    $tip.empty();
    $tip.append($('<p class="chart__tip-day"></p>').text(dayHeading(day)));

    [
      { name: 'Completed', value: day.completed || 0, className: 'is-completed' },
      { name: 'Pending payment', value: day.pending || 0, className: 'is-pending' },
    ].forEach(function (row) {
      $('<p class="chart__tip-row"></p>')
        .addClass(row.className)
        .append($('<span class="chart__tip-name"></span>').text(row.name))
        .append($('<span class="chart__tip-value"></span>').text(count(row.value)))
        .appendTo($tip);
    });

    const $plot = $col.closest('.linechart__plot');
    $plot.find('.chart__col--active').removeClass('chart__col--active');
    $col.addClass('chart__col--active');
    placeCursor($plot, $col.index(), day);

    // Shown before measuring: a hidden element has no width to centre on.
    $tip.addClass('is-visible');
    positionTip($plot, $tip, $col.index());
  }

  function hideTip($chart, $tip) {
    $tip.removeClass('is-visible');
    const $plot = $chart.find('.linechart__plot');
    $plot.find('.chart__col--active').removeClass('chart__col--active');
    $plot.find('.linechart__cursor').removeClass('is-visible');
  }

  /** One series as an array of plotted points, in the SVG's 0..100 space. */
  function pointArr(series, field, peak) {
    const n = series.length;
    return series.map(function (d, i) {
      return { x: xPct(i, n), y: yPct(d[field] || 0, peak) };
    });
  }

  /**
   * The cubic segments threading smoothly through a set of points — the curve the Figma shows,
   * not the straight dog-legs between days. A *monotone* cubic (Fritsch–Carlson tangents)
   * rendered as Bézier curves: it keeps the Figma's soft shape but never overshoots the data.
   *
   * That last part is the point. A plain Catmull-Rom spline swings its control points off the
   * neighbours, so a quiet run of zero days followed by a steep climb pulls the curve *below*
   * the zeros (a sag toward the axis) and a sharp peak arches *above* the busiest day. Monotone
   * tangents forbid both: a flat run stays flat, a climb only climbs, a peak is a rounded top at
   * the real value. Returns the `C …` commands that follow an opening `M` at `pts[0]`.
   */
  function curveThrough(pts) {
    const n = pts.length;
    if (n < 2) {
      return '';
    }

    const dx = [];
    const delta = [];
    for (let i = 0; i < n - 1; i++) {
      dx[i] = pts[i + 1].x - pts[i].x;
      delta[i] = dx[i] === 0 ? 0 : (pts[i + 1].y - pts[i].y) / dx[i];
    }

    // Tangent at each point: the average of the two secants around it, flattened to 0 wherever
    // the slope changes sign (a peak or a trough) so the curve turns over at the point itself.
    const m = [];
    m[0] = delta[0];
    m[n - 1] = delta[n - 2];
    for (let i = 1; i < n - 1; i++) {
      m[i] = delta[i - 1] * delta[i] <= 0 ? 0 : (delta[i - 1] + delta[i]) / 2;
    }

    // The monotonicity guard: clamp each tangent into the circle of radius 3 against its secant,
    // and zero both ends of a flat segment, so no segment can bulge past its endpoints.
    for (let i = 0; i < n - 1; i++) {
      if (delta[i] === 0) {
        m[i] = 0;
        m[i + 1] = 0;
        continue;
      }
      const a = m[i] / delta[i];
      const b = m[i + 1] / delta[i];
      const s = a * a + b * b;
      if (s > 9) {
        const tau = 3 / Math.sqrt(s);
        m[i] = tau * a * delta[i];
        m[i + 1] = tau * b * delta[i];
      }
    }

    let d = '';
    for (let i = 0; i < n - 1; i++) {
      const c1x = pts[i].x + dx[i] / 3;
      const c1y = pts[i].y + (m[i] * dx[i]) / 3;
      const c2x = pts[i + 1].x - dx[i] / 3;
      const c2y = pts[i + 1].y - (m[i + 1] * dx[i]) / 3;
      d +=
        ' C ' +
        c1x.toFixed(2) +
        ' ' +
        c1y.toFixed(2) +
        ', ' +
        c2x.toFixed(2) +
        ' ' +
        c2y.toFixed(2) +
        ', ' +
        pts[i + 1].x.toFixed(2) +
        ' ' +
        pts[i + 1].y.toFixed(2);
    }
    return d;
  }

  /** The smooth line through a set of points. */
  function lineD(pts) {
    if (!pts.length) {
      return '';
    }
    const start = 'M ' + pts[0].x.toFixed(2) + ' ' + pts[0].y.toFixed(2);
    return pts.length < 2 ? start : start + curveThrough(pts);
  }

  /** The same curve, closed down to the baseline, for the soft fill under the line. */
  function areaD(pts) {
    if (!pts.length) {
      return '';
    }
    const x0 = pts[0].x.toFixed(2);
    const base = BASE_Y.toFixed(2);
    let d = 'M ' + x0 + ' ' + base + ' L ' + x0 + ' ' + pts[0].y.toFixed(2);
    if (pts.length >= 2) {
      d += curveThrough(pts);
    }
    d += ' L ' + pts[pts.length - 1].x.toFixed(2) + ' ' + base + ' Z';
    return d;
  }

  /**
   * The glowing light at the head of the completed line — the Figma's moving point. It rides
   * the last (most recent) day, so a day's events landing lifts the line and the glow rises
   * with it: the AI growing, shown. Placed as an HTML element (percentage left/top on the
   * plot) rather than an SVG circle, so the `preserveAspectRatio="none"` stretch cannot flatten
   * it into an ellipse — the dots and cursor are positioned the same way, for the same reason.
   */
  function placePulse($chart, pt) {
    if (!pt) {
      return;
    }
    $chart.find('.linechart__pulse').css({ left: pt.x + '%', top: pt.y + '%' });
  }

  /** Write both lines and both fills onto the SVG already in the panel, and move the glow. */
  function setPaths($chart, compPts, pendPts) {
    const svg = $chart.find('.linechart')[0];
    if (!svg) {
      return;
    }
    svg.querySelector('.linechart__area--completed').setAttribute('d', areaD(compPts));
    svg.querySelector('.linechart__area--pending').setAttribute('d', areaD(pendPts));
    svg.querySelector('.linechart__line--completed').setAttribute('d', lineD(compPts));
    svg.querySelector('.linechart__line--pending').setAttribute('d', lineD(pendPts));
    placePulse($chart, compPts[compPts.length - 1]);
  }

  /** Drop any dash left on the blue line by an interrupted draw, so it reads whole again. */
  function clearDraw($chart) {
    const line = $chart.find('.linechart__line--completed')[0];
    if (line) {
      line.style.strokeDasharray = '';
      line.style.strokeDashoffset = '';
    }
  }

  const ECG_MS = 1100; // the reveal — long enough to read as a trace being drawn, not a flash

  /**
   * The ECG entrance: the blue line draws itself in from the left while the glowing light rides
   * the leading edge, then settles onto the final point where the CSS ring takes the pulse over.
   *
   * It is driven here rather than in CSS because the light has to sit exactly where the stroke
   * has reached — `getPointAtLength` reports that point on the live path, which no CSS transition
   * can. The dash runs in the path's normalised space (`pathLength="1"`): one dash of 1, hidden
   * by an offset of 1, is the whole stroke withheld; the offset easing to 0 draws it on.
   */
  function drawEcg($chart, endPt) {
    const line = $chart.find('.linechart__line--completed')[0];
    const $pulse = $chart.find('.linechart__pulse');
    if (!line || typeof line.getTotalLength !== 'function') {
      return;
    }
    const len = line.getTotalLength();
    if (!len || !isFinite(len)) {
      return;
    }

    line.style.strokeDasharray = '1';
    line.style.strokeDashoffset = '1';
    $pulse.css('opacity', 0);

    stopTween();
    const start = performance.now();

    function frame(now) {
      const t = Math.min(1, (now - start) / ECG_MS);
      const e = easeInOut(t);
      line.style.strokeDashoffset = String(1 - e);

      // getPointAtLength works in the SVG's own 0..100 space — exactly the percentage the HTML
      // glow is positioned in — so the light lands on the stroke's head whatever the stretch.
      const pt = line.getPointAtLength(len * e);
      $pulse.css({ left: pt.x + '%', top: pt.y + '%', opacity: Math.min(1, t * 5) });

      if (t < 1) {
        tween = requestAnimationFrame(frame);
      } else {
        tween = null;
        line.style.strokeDasharray = '';
        line.style.strokeDashoffset = '';
        placePulse($chart, endPt);
        $pulse.css('opacity', '');
      }
    }

    tween = requestAnimationFrame(frame);
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  // Ease in and out, so a live change leaves and arrives gently rather than at a constant clip.
  function easeInOut(t) {
    return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
  }

  // An attribute-safe escape for the accessible names written straight into the markup.
  function esc(value) {
    return MaitAI.shell.escapeHtml(value).replace(/"/g, '&quot;');
  }

  /**
   * Which days get a printed label. Every day keeps a slot (so the slots stay aligned 1:1 with
   * the plot's columns), but over `MAX_LABELS` days only an even sample carries text: index 0,
   * then every `stride`, and always the last day — with a stepped label dropped when it would
   * crowd that forced final one. Returns a predicate over the day index.
   */
  function labelSampler(n) {
    const stride = Math.max(1, Math.ceil(n / MAX_LABELS));
    return function (i) {
      if (i === n - 1) {
        return true;
      }
      if (i % stride !== 0) {
        return false;
      }
      return n - 1 - i >= stride; // leave room for the forced last label
    };
  }

  /**
   * Which days the chart currently holds — the labels, not the values.
   *
   * It is what decides whether the next response can be moved into the columns already on
   * screen or has to replace them. Ninety days answering with ninety of the same days is a
   * refresh; ninety answering with seven is a different question having been asked.
   */
  let drawnDays = '';

  function seriesKey(series) {
    return series
      .map(function (day) {
        return day.label;
      })
      .join('|');
  }

  /**
   * The trend, as two lines.
   *
   * Two paths, and which one runs is the whole of what makes this screen live. The same days
   * coming back with new numbers have their lines *moved* — the points slide to their new
   * heights — while a different set of days is drawn from scratch, left to right.
   */
  function renderChart(series) {
    const $chart = $('#chart');

    if (!series.length) {
      drawnDays = '';
      view.series = [];
      view.peak = 1;
      $chart
        .empty()
        .append($('<p class="empty-state"></p>').text('No AI events recorded in this period yet.'));
      return;
    }

    const key = seriesKey(series);
    if (key === drawnDays && $chart.find('.chart__col').length === series.length) {
      updateChart($chart, series);
      return;
    }

    drawnDays = key;
    buildChart($chart, series);
  }

  /** Draw the chart from scratch and play the entrance — the lines drawing in from the left. */
  function buildChart($chart, series) {
    // A rebuild (a range change, mostly) replaces the SVG a running tween is still writing to.
    stopTween();
    view.series = series.map(function (d) {
      return {
        completed: d.completed || 0,
        pending: d.pending || 0,
        label: d.label,
        short_label: d.short_label,
      };
    });
    view.peak = linePeak(series);

    const compPts = pointArr(series, 'completed', view.peak);
    const pendPts = pointArr(series, 'pending', view.peak);

    const cols = series
      .map(function (day) {
        // Focusable and named, so the reading is available without a pointer at all: the
        // column is the unit that means something, the line beneath it is the reading.
        return (
          '<div class="chart__col" tabindex="0" role="img" aria-label="' +
          esc(daySummary(day)) +
          '"></div>'
        );
      })
      .join('');

    // Each sampled axis slot carries the date, the weekday above it, and the quantity under it —
    // the day's total AI events. The weekday alone ("Sun Mon Tue…") could not say *which* Sunday,
    // so a run of quiet leading days read as an undated row of zeros; the date ("12 Nov") is what
    // lets the eye place the window and see it running up to today. The count is the number the
    // line is a picture of, so it sits on the same column. Unsampled slots are empty: they hold
    // their share of the width so the labels that do print stay under their points.
    const labelled = labelSampler(series.length);
    const labels = series
      .map(function (day, i) {
        if (!labelled(i)) {
          return '<span class="chart__label chart__label--empty"></span>';
        }
        return (
          '<span class="chart__label">' +
          '<span class="chart__label-dow">' +
          MaitAI.shell.escapeHtml(day.short_label || '') +
          '</span>' +
          '<span class="chart__label-day">' +
          MaitAI.shell.escapeHtml(day.label || day.short_label) +
          '</span>' +
          '<span class="chart__label-qty">' +
          count(dayQty(day)) +
          '</span>' +
          '</span>'
        );
      })
      .join('');

    // Pending is drawn first so completed sits over it where they cross — the legend's order.
    $chart.html(
      '<div class="linechart__plot">' +
        '<svg class="linechart" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">' +
        // The vertical wash under the blue line — full near the stroke, fading to nothing at the
        // baseline. objectBoundingBox units, so it fades top-to-bottom whatever the stretch.
        '<defs><linearGradient id="linechart-fill" x1="0" y1="0" x2="0" y2="1">' +
        '<stop class="linechart__stop linechart__stop--top" offset="0" />' +
        '<stop class="linechart__stop linechart__stop--bottom" offset="1" />' +
        '</linearGradient></defs>' +
        '<path class="linechart__area linechart__area--pending" d="' +
        areaD(pendPts) +
        '" />' +
        '<path class="linechart__area linechart__area--completed" d="' +
        areaD(compPts) +
        '" />' +
        '<path class="linechart__line linechart__line--pending" pathLength="1" d="' +
        lineD(pendPts) +
        '" />' +
        '<path class="linechart__line linechart__line--completed" pathLength="1" d="' +
        lineD(compPts) +
        '" />' +
        '</svg>' +
        '<div class="linechart__cols">' +
        cols +
        '</div>' +
        '<div class="linechart__cursor" aria-hidden="true">' +
        '<span class="linechart__guide"></span>' +
        '<span class="linechart__dot linechart__dot--pending"></span>' +
        '<span class="linechart__dot linechart__dot--completed"></span>' +
        '</div>' +
        '<span class="linechart__pulse" aria-hidden="true"></span>' +
        '<div class="chart__tip" role="status" aria-live="polite"></div>' +
        '</div>' +
        '<div class="linechart__axis">' +
        labels +
        '</div>'
    );

    // The yellow pending line only exists on the chart when a day actually has pending payment.
    const $plot = $chart.find('.linechart__plot');
    $plot.toggleClass('has-pending', hasPending(series));
    placePulse($chart, compPts[compPts.length - 1]);

    // The entrance. Reduced motion gets the finished chart at once. Otherwise the blue line is
    // drawn in like an ECG trace — the stroke revealing left to right while the glowing light
    // rides its leading edge — and the fill and the faint pending line come up with it.
    if (reduceMotion) {
      $plot.addClass('is-drawn');
    } else {
      // The fill and pending line animate off `is-drawn` (CSS); the blue line and its travelling
      // glow are driven here so the light stays pinned to the exact point the stroke has reached.
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          $plot.addClass('is-drawn');
        });
      });
      drawEcg($chart, compPts[compPts.length - 1]);
    }

    // Namespaced and unbound first. The panel is re-rendered whenever the range changes, and
    // `html()` replaces the columns but not handlers delegated from the container they hung
    // off — without this, a morning of changing the range stacks up a set per render.
    const $tip = $chart.find('.chart__tip');
    $chart
      .off('.charttip')
      .on('mouseenter.charttip focusin.charttip', '.chart__col', function () {
        showTip($chart, $tip, $(this), view.series[$(this).index()]);
      })
      .on('mouseleave.charttip focusout.charttip', '.chart__col', function () {
        hideTip($chart, $tip);
      });
  }

  /**
   * The same days, with new numbers — slide the lines to their new shape.
   *
   * Rebuilding would throw the paths away and replay the entrance across a chart somebody is
   * reading, drop any keyboard focus, and blink out an open readout. Instead the points are
   * tweened from where they are to where they now are, frame by frame, which is the update
   * being *shown*: a day that gained four events is a line that visibly lifts by them. The peak
   * is tweened too, so one busy day lifting the ceiling lets every other point settle to meet
   * it rather than the whole chart silently rescaling.
   */
  function updateChart($chart, series) {
    const from = {
      series: view.series.map(function (d) {
        return { completed: d.completed || 0, pending: d.pending || 0 };
      }),
      peak: view.peak,
    };
    const toPeak = linePeak(series);
    const n = series.length;

    // A live tick can land mid-entrance; clear any dash the interrupted draw left on the blue
    // line so the update tweens a whole line, not a half-drawn one.
    clearDraw($chart);
    $chart.find('.linechart__pulse').css('opacity', '');

    // The yellow line appears or retires with the data: a day's payment clearing can empty the
    // pending series, and a fresh pending event can bring it back.
    $chart.find('.linechart__plot').toggleClass('has-pending', hasPending(series));

    // The columns' meaning is updated at once — the accessible name a screen reader would
    // announce is the new truth immediately, even as the line is still travelling to it. The
    // quantity under a day label updates with it, for the same reason — but only the sampled
    // slots carry one, so each count is written into its own slot rather than by a running index.
    const $cols = $chart.find('.chart__col');
    const $labels = $chart.find('.chart__label');
    series.forEach(function (day, i) {
      $cols.eq(i).attr('aria-label', daySummary(day));
      const $q = $labels.eq(i).find('.chart__label-qty');
      if ($q.length) {
        $q.text(count(dayQty(day)));
      }
    });

    // The labels carry into `view` now so an open tooltip reads the fresh day; the values are
    // what the frames below tween.
    view.series = series.map(function (d) {
      return {
        completed: d.completed || 0,
        pending: d.pending || 0,
        label: d.label,
        short_label: d.short_label,
      };
    });

    stopTween();

    const start = performance.now();

    function frame(now) {
      const t = reduceMotion ? 1 : Math.min(1, (now - start) / MOVE_MS);
      const e = easeInOut(t);
      const peak = lerp(from.peak, toPeak, e);

      const compPts = series.map(function (d, i) {
        return {
          x: xPct(i, n),
          y: yPct(lerp(from.series[i].completed, d.completed || 0, e), peak),
        };
      });
      const pendPts = series.map(function (d, i) {
        return {
          x: xPct(i, n),
          y: yPct(lerp(from.series[i].pending, d.pending || 0, e), peak),
        };
      });

      setPaths($chart, compPts, pendPts);
      view.peak = peak;

      // Keep an open readout and its dots glued to the line as it moves under them.
      const $active = $chart.find('.chart__col--active');
      if ($active.length) {
        const i = $active.index();
        const $plot = $chart.find('.linechart__plot');
        placeCursor($plot, i, view.series[i]);
        positionTip($plot, $chart.find('.chart__tip'), i);
      }

      if (t < 1) {
        tween = requestAnimationFrame(frame);
      } else {
        tween = null;
        view.peak = toPeak;
      }
    }

    tween = requestAnimationFrame(frame);
  }

  /* What each card is currently showing, so a beat that changed nothing leaves it alone. */
  const shownRows = {};

  function renderException(key, payload) {
    // Rolled like the tiles. This is the number most likely to change while somebody is
    // actually looking at the screen — a payment verified in the field is a card that ticks
    // down — and one that snaps from 12 to 11 between two glances is a change nobody saw.
    MaitAI.ui.roll($('[data-count="' + key + '"]'), count(payload.count));
    MaitAI.ui.queueLink(key, payload.count);

    // Rows are rebuilt only when they are actually different. Unconditionally emptying and
    // re-appending would replay the row cascade on six cards twice a minute — motion that
    // announces a change when nothing changed, which is how a screen teaches the people
    // reading it to stop believing its movement.
    const signature = JSON.stringify(payload.rows || []);
    if (shownRows[key] === signature) {
      return;
    }
    shownRows[key] = signature;

    const $rows = $('[data-rows="' + key + '"]').empty();
    if (!payload.rows || !payload.rows.length) {
      $rows.append($('<p class="exception__meta"></p>').text('Nothing needs attention.'));
      return;
    }

    payload.rows.forEach(function (row, index) {
      $('<div class="exception__row"></div>')
        // Down the card rather than all at once, at half the stagger the cards themselves
        // use: these are inside something that has already arrived, and a second full-speed
        // cascade within it competes with the one that brought the card in.
        .css('--i', index * 30)
        .append($('<p class="exception__label"></p>').text(row.label))
        .append(
          $('<p class="exception__meta"></p>')
            .addClass(row.severity === 'error' ? 'exception__meta--error' : '')
            .text(row.meta)
        )
        .appendTo($rows);
    });
  }

  /**
   * Zones, ranked by the work done in them.
   *
   * The panel head office reads: Bahraich against Pratapgarh, over whatever range the control
   * at the top is showing. A bar rather than a number alone, because the question this answers
   * is comparative — "which zone is quiet" is a shape, and nineteen figures in a column is not.
   *
   * A zone that did nothing still appears. A zone missing from the panel reads as a zone that
   * does not exist; a zone showing zero reads as a zone that did no work, and only one of
   * those is ever true here.
   *
   * Two paths, the same split the chart above it makes and for the same reason. The zones
   * coming back with new numbers are *moved*; a different set of zones is drawn from scratch.
   * Rebuilding on every beat replayed the entrance animation on rows somebody was reading,
   * twice a minute, on a screen that is left open all morning — a panel visibly flickering
   * while reporting that nothing had changed.
   */

  /** Which zones are currently drawn. The set, not the order — see `orderZones`. */
  let drawnZones = '';

  function zonesKey(rows) {
    return rows
      .map(function (zone) {
        return zone.code;
      })
      .sort()
      .join('|');
  }

  function renderZones(data) {
    const rows = data.results || [];
    // Nothing to compare is not an empty panel, it is no panel. On a network nobody has
    // divided into zones yet this would be a box asking a question that has no answer set up.
    $('#zone-panel').prop('hidden', !rows.length);
    if (!rows.length) {
      drawnZones = '';
      return;
    }

    $('#zone-total').text(count(data.total) + ' events across ' + rows.length + ' zones');

    // Scaled against the busiest zone rather than against the total, so the quiet ones are
    // still a readable length instead of a sliver against a leader.
    const peak = Math.max(
      1,
      ...rows.map(function (zone) {
        return zone.events || 0;
      })
    );

    const $rows = $('#zone-rows');
    const key = zonesKey(rows);
    if (key === drawnZones && $rows.children('.zone-row').length === rows.length) {
      updateZones($rows, rows, peak);
    } else {
      drawnZones = key;
      buildZones($rows, rows, peak);
    }

    const stray = data.unassigned_events || 0;
    $('#zone-unplaced')
      .prop('hidden', !stray)
      .text(
        stray
          ? count(stray) +
              ' more at ' +
              count(data.unassigned_plants) +
              ' BMC/MCC in no zone, so these rows do not add up to the total above.'
          : ''
      );
  }

  function buildZones($rows, zones, peak) {
    $rows.html(
      zones
        .map(function (zone, index) {
          return (
            // Keyed by code, which is what lets a later beat find this row again rather than
            // replacing it — and what lets the panel re-rank without redrawing.
            '<div class="zone-row" data-zone="' +
            MaitAI.shell.escapeHtml(zone.code) +
            '" style="--i:' +
            index * 30 +
            '">' +
            '<span class="zone-row__name">' +
            MaitAI.shell.escapeHtml(zone.name) +
            // The chilling centres in it, on the line beneath. A zone name means little to
            // anybody who does not already know the region; the centres are what it is.
            '<span class="zone-row__plants"></span></span>' +
            '<span class="zone-row__bar"><span class="zone-row__fill"></span></span>' +
            '<span class="zone-row__value"><span class="zone-row__count"></span>' +
            '<span class="zone-row__share"></span></span>' +
            '</div>'
          );
        })
        .join('')
    );
    // Filled through the same path every later beat takes, so one place decides what a row
    // says. It runs before the browser has resolved a style for these nodes, so the fills
    // arrive at their width rather than transitioning to it — the entrance here is the row
    // rising in, and a bar that also grew would be the same quantity animated twice.
    updateZones($rows, zones, peak);
  }

  /**
   * The same zones, with new numbers.
   *
   * Moving the widths lets the transition in dashboard.css carry each bar from where it was to
   * where it now is — the update being *shown* rather than merely applied — and the counts
   * roll like every other figure on this screen. A beat that changed nothing moves nothing:
   * `roll` and the width assignment are both no-ops at the same value.
   */
  function updateZones($rows, zones, peak) {
    const held = {};
    $rows.children('.zone-row').each(function () {
      held[this.getAttribute('data-zone')] = $(this);
    });

    zones.forEach(function (zone) {
      const $row = held[zone.code];
      if (!$row) {
        return;
      }
      // Names drift as SAP re-sends the masters, and a centre can be moved between zones
      // while this screen is open, so the line beneath the name is rewritten rather than
      // assumed. `text` leaves the node alone when it is already saying this.
      $row.find('.zone-row__plants').text((zone.plant_names || []).join(', ') || 'no BMC/MCC yet');
      $row.find('.zone-row__fill').css('width', ((zone.events || 0) / peak) * 100 + '%');
      MaitAI.ui.roll($row.find('.zone-row__count'), count(zone.events));
      $row.find('.zone-row__share').text((zone.share_percent || 0).toFixed(1) + '%');
    });

    orderZones($rows, zones, held);
  }

  /**
   * The ranking, once the numbers have moved.
   *
   * Only rows that are actually in the wrong place are moved. Re-appending all of them would
   * restart the entrance animation on every row — the flicker this split exists to stop — for
   * a re-rank that concerns two of them. A row that does move replays it, which is the right
   * amount of noise for a zone that has just overtaken another.
   */
  function orderZones($rows, zones, held) {
    zones.forEach(function (zone, index) {
      const $row = held[zone.code];
      if (!$row) {
        return;
      }
      const current = $rows.children('.zone-row').eq(index);
      if (current[0] !== $row[0]) {
        $row.insertBefore(current);
      }
    });
  }

  const QUEUES = {
    'pending-payments': 'pending_payments',
    'failed-otps': 'failed_otps',
    'low-stock': 'low_stock',
    'stale-indents': 'stale_indents',
    'overdue-checks': 'overdue_checks',
    'declined-checks': 'declined_checks',
  };

  /**
   * Unsettled AI — members carrying a carry-forward balance.
   *
   * The same card shape as an exception queue (count, three sampled lines, an Open that raises
   * the shared dialog), but rendered on its own rather than through `renderException` for two
   * reasons: it is deliberately *not* summed into the red "Needs attention" badge — a
   * carry-forward is normal operation, not a fault — and its empty state is "everything is
   * settled", not "nothing needs attention". The total owed rides the legend line, like the
   * zone panel's total, and the member count rolls like every figure on this screen.
   */
  function renderCarryForward(payload) {
    MaitAI.ui.roll($('[data-count="carry-forward"]'), count(payload.count));
    // Toggles the Open button and the card's linked styling with the count.
    MaitAI.ui.queueLink('carry-forward', payload.count);

    const owed =
      payload.total !== null && payload.total !== undefined
        ? '₹' + Number(payload.total).toLocaleString('en-IN', { maximumFractionDigits: 0 })
        : '₹0';
    const n = payload.count || 0;
    $('#carry-total').text(
      n
        ? count(n) + (n === 1 ? ' member · ' : ' members · ') + owed + ' outstanding'
        : 'Nothing outstanding'
    );

    // Rebuilt only when the rows actually differ, like the exception cards — a half-minute beat
    // must not replay the row cascade over a card nobody has touched.
    const signature = JSON.stringify(payload.rows || []);
    if (shownRows['carry-forward'] === signature) {
      return;
    }
    shownRows['carry-forward'] = signature;

    const $rows = $('[data-rows="carry-forward"]').empty();
    if (!payload.rows || !payload.rows.length) {
      $rows.append(
        $('<p class="exception__meta"></p>').text(
          'No member is carrying an AI balance — everything is settled.'
        )
      );
      return;
    }

    payload.rows.forEach(function (row, index) {
      $('<div class="exception__row"></div>')
        .css('--i', index * 30)
        .append($('<p class="exception__label"></p>').text(row.label))
        .append($('<p class="exception__meta"></p>').text(row.meta))
        .appendTo($rows);
    });
  }

  function renderExceptions(data) {
    let total = 0;

    // Summed from the same list the cards are drawn from. Adding a queue used to mean editing
    // an addition here as well, and the badge quietly kept counting four of five.
    Object.keys(QUEUES).forEach(function (name) {
      const queue = data[QUEUES[name]] || {};
      total += queue.count || 0;
      renderException(name, queue);
    });

    MaitAI.shell.setExceptionCount(total);
  }

  // ------------------------------------------------------------------------------------
  // Load
  // ------------------------------------------------------------------------------------
  /**
   * One reading of the whole screen.
   *
   * Returns a promise over both requests rather than handling their failures itself: the
   * loop above it needs to know whether the screen is current, and each half still renders
   * on its own the moment it lands — a trends call that times out must not hold back five
   * summary figures that arrived.
   */
  function load(days) {
    return $.when(
      api.dashboardSummary().done(function (data) {
        renderSummary(data);
        renderExceptions(data.exceptions || {});
      }),
      // The unsettled-AI panel is its own read, because it is the one that costs seconds on the
      // server: in the same response as the tiles it held the headline numbers back until it was
      // computed. On its own beat the tiles land at once and this panel fills in when it is ready.
      api.dashboardCarryForward().done(function (data) {
        renderCarryForward(data.carry_forward || {});
        // Warm the dialog behind the card so opening a record is instant rather than a spinner —
        // carry-forward is the one queue whose detail is seconds to compute, and the same read that
        // filled this panel has just warmed the server, so this lands cheaply. Deferred to idle so
        // it never competes with the screen's own first paint.
        whenIdle(function () {
          MaitAI.queueModal.prefetch('carry-forward');
        });
      }),
      api.dashboardTrends({ granularity: 'daily', days: days }).done(function (data) {
        renderChart(data.results || []);
      }),
      // Same beat as the rest, so the zone rows and the chart above them are always
      // describing the same window — two reads on different clocks would let a range change
      // land on one and not the other.
      api.zonePerformance({ days: days }).done(renderZones),
      // The UP map reads the same window: the districts shade and the dots fall over whatever
      // range the operator picked above. Its own read, like the panels, so a slow geo fetch
      // never holds the tiles back.
      api.aiGeo({ days: days }).done(function (data) {
        if (MaitAI.dashboardMap) {
          MaitAI.dashboardMap.update(data || {});
        }
      })
    );
  }

  // ------------------------------------------------------------------------------------
  // Staying current
  // ------------------------------------------------------------------------------------
  /** The loop, once the page has mounted. Held here so the whole file can ask it to refetch. */
  let loop = null;

  /* Whether anything has ever landed. Until it has, a failure is the screen rather than a
     gap in it, and it is said out loud. */
  let loaded = false;

  /* How many beats in a row may be missed before the page says so in a banner. */
  const QUIET_MISSES = 2;

  /** What the indicator is currently showing, so its "how long ago" can keep ageing. */
  const indicator = { name: 'paused', lastOk: null };

  /** How often the indicator re-reads its own age. Text only; nothing is fetched. */
  const AGE_MS = 15000;

  let queueBound = false;

  /**
   * Whether a queue dialog is open over the page.
   *
   * The beat is held while one is. Rows behind a modal cannot be read, so refreshing them is
   * churn nobody sees — and `showModal` makes the page behind it inert, which would leave a
   * count animating in front of an operator who cannot reach it.
   */
  function queueOpen() {
    const dialog = document.getElementById('queue-modal');
    if (!dialog) {
      return false;
    }
    if (!queueBound) {
      queueBound = true;
      // The dialog is built lazily, on first open, so this is the earliest the listener can
      // be attached. Without it the screen would come back to figures as old as the dialog.
      dialog.addEventListener('close', function () {
        loop.refresh();
      });
    }
    return dialog.open;
  }

  /** How long ago, in the words somebody would actually use for it. */
  function since(date) {
    if (!date) {
      return 'not yet';
    }
    const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
    if (seconds < 45) {
      return 'just now';
    }
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) {
      return minutes === 1 ? 'a minute ago' : minutes + ' minutes ago';
    }
    // Past an hour the exact figure has stopped being the point. Something is wrong — a beat
    // is thirty seconds — and "over an hour ago" is the sentence that says so.
    return 'over an hour ago';
  }

  /**
   * The indicator, in the topbar beside the date.
   *
   * A screen that changes on its own has to say that it does, and say when it last managed
   * it. Without this line an operator has no way to tell a quiet morning from a dashboard
   * that stopped fetching an hour ago — and the second one is a screen actively misleading
   * somebody, because every figure on it still looks perfectly current.
   */
  function paintIndicator(name, info) {
    indicator.name = name;
    if (info && Object.prototype.hasOwnProperty.call(info, 'lastOk')) {
      indicator.lastOk = info.lastOk;
    }

    const $live = $('#live');
    if (!$live.length) {
      return;
    }

    let text;
    if (name === 'offline') {
      text = 'Offline';
    } else if (name === 'stale') {
      text = 'Reconnecting…';
    } else if (name === 'updating') {
      text = indicator.lastOk ? 'Updating…' : 'Loading…';
    } else if (name === 'paused') {
      text = 'Paused';
    } else {
      text = 'Live · ' + since(indicator.lastOk);
    }

    $live.attr('data-state', name).find('.live__text').text(text);
  }

  /**
   * A beat that did not land.
   *
   * One missed beat is a laptop lid, a wifi hop or a deploy restarting gunicorn, and covering
   * the dashboard in a red banner each time one happens is how a banner stops being read. The
   * indicator has already gone amber, which is the honest amount to say about it.
   *
   * Two in a row is something worth interrupting for. So is the very first load, whatever the
   * count — there are no figures behind the banner for the operator to go on looking at.
   */
  function reportMiss(problem, misses) {
    if (!loaded || misses >= QUIET_MISSES) {
      showError(problem);
    }
  }

  $(function () {
    // No session, no dashboard. Done before any request so the page does not flash a
    // half-rendered shell on the way to the login screen.
    if (!MaitAI.shell.requireSession()) {
      return;
    }
    MaitAI.shell.mount();
    // Every card opens its own queue over this page.
    MaitAI.queueModal.mount();

    $('#today-date').text(
      new Date().toLocaleDateString('en-IN', {
        day: '2-digit',
        month: 'short',
        year: 'numeric',
      })
    );

    api.me().fail(function () {
      // A stale token that the refresh could not rescue. api.js has already cleared it.
      window.location.replace('login.html');
    });

    loop = MaitAI.live.create({
      // Read at the moment of the beat, not captured: the range control changes underneath
      // this loop, and a closure over the value it held at mount would keep fetching the
      // week an operator stopped looking at twenty minutes ago.
      request: function () {
        return load(Number($('#range').val()));
      },
      held: queueOpen,
      onFail: reportMiss,
      onState: function (name, info) {
        if (name === 'live') {
          loaded = true;
          // Whatever the last failure put on screen is no longer true. Cleared on the way
          // back rather than left for somebody to dismiss — an alert about a request that
          // has since succeeded is an alert that teaches people to close alerts unread.
          MaitAI.shell.clearAlert();
        }
        paintIndicator(name, info);
      },
    });

    // The first load goes through the loop as well, rather than being a separate call before
    // it. One path means the indicator is honest from the first frame — "Loading…", then the
    // time it landed — that the first failure is reported by the same code as every later
    // one, and that there is no window where the page has data the loop thinks it has not
    // fetched.
    loop.start().refresh();

    // The figures age whether or not anything is fetched, so the line that says how old they
    // are has to be rewritten as they do. Text only, and skipped in a background tab, where
    // there is nobody to read it and the beat is stopped anyway.
    window.setInterval(function () {
      if (!document.hidden && indicator.name === 'live') {
        paintIndicator('live');
      }
    }, AGE_MS);

    $('#live').on('click', function () {
      loop.refresh();
    });

    $('#range').on('change', function () {
      // Through the loop rather than a bare `load`, so the beat restarts from this moment.
      // Otherwise a poll already due a second from now would repeat the same request and
      // land a second answer on a chart that is still drawing the first.
      loop.refresh();
    });

    $('#export').on('click', function () {
      // The reports screen builds the query and streams the file with the bearer token
      // attached; a bare link here would arrive unauthenticated.
      window.location.href = 'reports.html';
    });

    // The Unsettled AI panel's download — the whole carry-forward list as a workbook. Streamed
    // through `api.download` (not a bare link) so the bearer token and the tunnel header ride
    // with it, exactly as the AI-events export does; a plain href would arrive unauthenticated.
    //
    // The wait is shown the way the Backup screen shows it (backup.js): a bar that is an
    // indeterminate stripe while the server assembles the workbook, then a real fraction once
    // bytes arrive against a known length, then green when the file is saved or red if it failed.
    function carrySetFraction(fraction) {
      const $bar = $('#carry-bar');
      if (fraction === null || fraction === undefined) {
        $bar.addClass('is-indeterminate');
        $('#carry-fill').css('width', '30%');
        return;
      }
      $bar.removeClass('is-indeterminate');
      $('#carry-fill').css('width', Math.round(fraction * 100) + '%');
    }

    // Both of the card's downloads — the Unsettled list and the Settled-from-MAIT list — run the
    // same way (the only difference is the path, the filename and the button's idle label), so one
    // function drives either. `opts`: { $btn, $label, idleLabel, path, filename, errorMsg }.
    function runCarryDownload(opts) {
      const $btn = opts.$btn;
      const $label = opts.$label;
      const $status = $('#carry-status');

      if ($btn.prop('disabled')) {
        return;
      }
      MaitAI.shell.clearAlert();
      $btn.prop('disabled', true).attr('aria-busy', 'true');
      $label.text('Preparing…');
      $('#carry-bar').addClass('is-indeterminate').removeClass('is-done is-error');
      $('#carry-fill').css('width', '0%');
      $status.text('Building the workbook on the server…');
      $('#carry-progress').prop('hidden', false);

      api
        .download(opts.path, opts.filename, function (progress) {
          if (progress.phase === 'preparing') {
            $('#carry-bar').addClass('is-indeterminate');
            $status.text('Building the workbook on the server…');
            $label.text('Preparing…');
          } else if (progress.phase === 'receiving') {
            carrySetFraction(progress.fraction);
            if (progress.fraction === null || progress.fraction === undefined) {
              $status.text('Downloading…');
              $label.text('Downloading…');
            } else {
              const pct = Math.round(progress.fraction * 100);
              $status.text('Downloading… ' + pct + '%');
              $label.text(pct + '%');
            }
          } else if (progress.phase === 'done') {
            carrySetFraction(1);
          }
        })
        .then(function () {
          $('#carry-bar').removeClass('is-indeterminate').addClass('is-done');
          $('#carry-fill').css('width', '100%');
          $status.text('Saved — check your browser’s downloads folder.');
          $btn.prop('disabled', false).removeAttr('aria-busy');
          $label.text(opts.idleLabel);
        })
        .catch(function () {
          $('#carry-bar').removeClass('is-indeterminate').addClass('is-error');
          $('#carry-fill').css('width', '100%');
          $status.text('The export could not be produced. Nothing was downloaded.');
          MaitAI.shell.alert(opts.errorMsg);
          $btn.prop('disabled', false).removeAttr('aria-busy');
          $label.text(opts.idleLabel);
        });
    }

    $('#carry-export').on('click', function () {
      runCarryDownload({
        $btn: $('#carry-export'),
        $label: $('#carry-export-label'),
        idleLabel: 'Export Excel',
        path: '/reports/unsettled/',
        filename: 'unsettled-ai.xlsx',
        errorMsg: 'The unsettled AI export could not be produced.',
      });
    });

    // The card's second download: what Finance has settled from the MAITs' payment — the members
    // that have left the Unsettled list, with the rupees settled for each.
    $('#carry-settled-export').on('click', function () {
      runCarryDownload({
        $btn: $('#carry-settled-export'),
        $label: $('#carry-settled-label'),
        idleLabel: 'Settled list',
        path: '/reports/unsettled/settlements/export/',
        filename: 'settled-from-mait.xlsx',
        errorMsg: 'The settled-from-MAIT export could not be produced.',
      });
    });

    // Import Finance's settled sheet. The button only opens the picker; the upload runs when a
    // file is chosen, and the card is reloaded after so the settled members drop off at once.
    $('#carry-import').on('click', function () {
      if ($('#carry-import').prop('disabled')) {
        return;
      }
      // Cleared first so choosing the same file twice still fires `change`.
      $('#carry-import-file').val('').trigger('click');
    });

    $('#carry-import-file').on('change', function (event) {
      const file = event.target.files && event.target.files[0];
      if (!file) {
        return;
      }
      const $btn = $('#carry-import');
      const $label = $('#carry-import-label');
      const $status = $('#carry-status');

      MaitAI.shell.clearAlert();
      $btn.prop('disabled', true).attr('aria-busy', 'true');
      $label.text('Uploading…');
      $('#carry-bar').addClass('is-indeterminate').removeClass('is-done is-error');
      $('#carry-fill').css('width', '0%');
      $status.text('Reading Finance’s settled sheet…');
      $('#carry-progress').prop('hidden', false);

      api
        .uploadSettledFromMait(file, function (pct) {
          carrySetFraction(pct / 100);
          $status.text('Uploading… ' + pct + '%');
        })
        .then(function (res) {
          $('#carry-bar').removeClass('is-indeterminate').addClass('is-done');
          $('#carry-fill').css('width', '100%');
          const unmatched = (res.unmatched || []).length;
          let msg = res.matched + ' of ' + res.rows + ' settled (₹' + (res.total || '0') + ')';
          if (unmatched) {
            msg += ' · ' + unmatched + ' code(s) matched no member';
          }
          $status.text(msg + '. Now off the Unsettled list.');
          $btn.prop('disabled', false).removeAttr('aria-busy');
          $label.text('Import settled');
          // The server has already dropped its cache; refetch so the card reflects the settlement.
          api.dashboardCarryForward().done(function (data) {
            renderCarryForward(data.carry_forward || {});
          });
        })
        .catch(function (err) {
          $('#carry-bar').removeClass('is-indeterminate').addClass('is-error');
          $('#carry-fill').css('width', '100%');
          $status.text('That sheet could not be read. Nothing was settled.');
          MaitAI.shell.alert((err && err.detail) || 'The settled sheet could not be read.');
          $btn.prop('disabled', false).removeAttr('aria-busy');
          $label.text('Import settled');
        });
    });
  });
})(jQuery, window.MaitAI);
