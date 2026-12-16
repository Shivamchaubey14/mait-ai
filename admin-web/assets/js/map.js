/**
 * The Uttar Pradesh map on the dashboard — where the AI work is happening.
 *
 * Points, plain and simple. The server hands the browser the GPS of each completed insemination
 * (`/dashboard/ai-geo/`) and this module drops one dot per point over a faint outline of the UP
 * districts, so the belt reads at a glance — the real spread of the work, not a district total.
 * It redraws on every call, so when the dashboard's day filter changes and re-queries, the dots
 * follow the latest data.
 *
 * Keyless and offline by design. The district outlines are bundled (assets/geo), the dots come
 * from your own API, and nothing is fetched from a third-party map or tile service — so there is
 * no API key to manage and no tile-usage-policy warning. The only library is Leaflet, vendored in
 * assets/vendor. If it failed to load, or the outline could not be fetched, or there are simply no
 * points yet, the panel says so in a line rather than throwing and taking the dashboard down.
 */
/* global L */
(function (MaitAI) {
  'use strict';

  // The map's colours are design tokens (tokens.css: --map-*). Leaflet paints a canvas and needs
  // them as values, so they are read from the stylesheet when the map is drawn.
  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  // Uttar Pradesh, roughly, so the map opens framed on the state even before the outline lands.
  const UP_BOUNDS = [
    [23.8, 77.0],
    [30.5, 84.8],
  ];

  let map = null;
  let outlineLayer = null;
  let pointLayer = null;
  let geo = null; // the loaded FeatureCollection of district outlines
  let geoPromise = null;
  let lastPoints = [];

  function el(id) {
    return document.getElementById(id);
  }

  function say(message) {
    const note = el('ai-map-note');
    if (note) {
      note.textContent = message || '';
      note.hidden = !message;
    }
  }

  // ----------------------------------------------------------------------------------
  // Faint district outlines — context only, no shading, no per-district tally
  // ----------------------------------------------------------------------------------
  function renderOutline() {
    if (outlineLayer) {
      map.removeLayer(outlineLayer);
    }
    outlineLayer = L.geoJSON(geo, {
      style: function () {
        return {
          fillColor: token('--map-land'),
          fillOpacity: 1,
          color: token('--map-border'),
          weight: 1,
          opacity: 0.7,
        };
      },
      onEachFeature: function (feature, layer) {
        const name = titleCase(feature.properties && feature.properties.d);
        if (name) {
          layer.bindTooltip(name, { sticky: true });
        }
      },
    }).addTo(map);
    outlineLayer.bringToBack(); // the land sits under the dots
  }

  function renderPoints(points) {
    if (pointLayer) {
      map.removeLayer(pointLayer);
    }
    pointLayer = L.layerGroup();
    points.forEach(function (pt) {
      // Semi-transparent dots, so where many inseminations pile up the red deepens on its own —
      // a natural read of the busy belts without a legend to decode.
      L.circleMarker([pt[0], pt[1]], {
        radius: 4,
        stroke: false,
        fillColor: token('--map-point'),
        fillOpacity: 0.5,
      }).addTo(pointLayer);
    });
    pointLayer.addTo(map);
  }

  function titleCase(name) {
    return (name || '').toLowerCase().replace(/\b\w/g, function (c) {
      return c.toUpperCase();
    });
  }

  // ----------------------------------------------------------------------------------
  // Set-up
  // ----------------------------------------------------------------------------------
  function ensureMap() {
    if (map || typeof L === 'undefined') {
      return map;
    }
    const container = el('ai-map');
    if (!container) {
      return null;
    }
    map = L.map(container, {
      preferCanvas: true, // thousands of dots as canvas, not thousands of DOM nodes
      scrollWheelZoom: false, // a map inside a scrolling page must not eat the scroll
      // No raster basemap, so no attribution control and no external tile service: the faint
      // district outlines draw the shape of UP, the dots sit on top, and the whole thing works
      // offline. OpenStreetMap's public tiles refuse this kind of embedding under their usage
      // policy, and a street basemap is noise under a points map anyway.
      attributionControl: false,
      maxZoom: 11,
      minZoom: 5,
      zoomSnap: 0.25,
    });
    map.fitBounds(UP_BOUNDS);
    // A page-scroll-safe zoom: the wheel zooms only once the map has focus (a click).
    map.on('focus', function () {
      map.scrollWheelZoom.enable();
    });
    map.on('blur', function () {
      map.scrollWheelZoom.disable();
    });
    return map;
  }

  function loadGeo() {
    if (geoPromise) {
      return geoPromise;
    }
    geoPromise = fetch('assets/geo/up-districts.geojson')
      .then(function (r) {
        if (!r.ok) throw new Error('outline ' + r.status);
        return r.json();
      })
      .then(function (data) {
        geo = data;
        return geo;
      });
    return geoPromise;
  }

  /**
   * Draw the map for a fresh set of points. Safe to call before the outline or the library are
   * ready — it waits for them, and says so if either never arrives. Called afresh on every filter
   * change, so the dots always reflect the latest query.
   *
   * `payload.points` is `[[lat, lng], …]`, exactly as `/dashboard/ai-geo/` returns them.
   */
  function update(payload) {
    const points = (payload && payload.points) || [];
    lastPoints = points;

    if (typeof L === 'undefined') {
      say('The map library could not be loaded.');
      return;
    }
    if (!ensureMap()) {
      return;
    }
    // The dots can draw without the outline; the outline only adds geographic context.
    say('');
    renderPoints(points);

    loadGeo()
      .then(function () {
        if (!outlineLayer) {
          renderOutline();
          // Frame the state tightly now that the outline is known — the whole of UP, no more.
          map.fitBounds(outlineLayer.getBounds(), { padding: [12, 12] });
          map.setMaxBounds(outlineLayer.getBounds().pad(0.4));
        }
        reportCount();
        // A panel that was hidden or resized while the map was away needs its size re-read.
        setTimeout(function () {
          map.invalidateSize();
        }, 0);
      })
      .catch(function () {
        // Dots still drew; only the outline is missing.
        reportCount();
      });
  }

  function reportCount() {
    if (!lastPoints.length) {
      say('No inseminations with a location in this range yet.');
    } else {
      say(
        lastPoints.length.toLocaleString() +
          (lastPoints.length === 1 ? ' insemination plotted' : ' inseminations plotted')
      );
    }
  }

  MaitAI.dashboardMap = { update: update };
})(window.MaitAI);
