/* Leaflet canvas tiles. Data from OpenFreeMap, OpenMapTiles and OpenStreetMap.
 * The saved Shanghai tiles use the same WGS84 / Web Mercator reference as online tiles.
 */
const Atlas = (() => {
  const center = [31.219, 121.461];
  const saved = (x, y, z) =>
    (z === 10 && x === 857 && y === 418) ||
    (z === 11 && [1714, 1715].includes(x) && [836, 837].includes(y)) ||
    (z === 12 && x >= 3428 && x <= 3431 && y >= 1672 && y <= 1675);
  const pois = new Map(),
    cache = new Map();
  let template,
    failed = 0,
    muted = false;
  function templates() {
    if (!template)
      template = fetch("https://tiles.openfreemap.org/planet", { signal: AbortSignal.timeout(7000) })
        .then((r) => r.json())
        .then((r) => {
          const url = r.tiles[0];
          if (!url.startsWith("https://tiles.openfreemap.org/planet/")) throw Error("Invalid tile source");
          return url;
        })
        .catch((err) => {
          template = null;
          throw err;
        });
    return template;
  }
  async function vector(x, y, z) {
    const key = z + "-" + x + "-" + y;
    if (cache.has(key)) return cache.get(key);
    const result = (async () => {
      const url = saved(x, y, z)
        ? "/static/atlas/" + key + ".pbf"
        : L.Util.template(await templates(), { x, y, z });
      const r = await fetch(url, { signal: AbortSignal.timeout(22000) });
      if (r.status === 204) return {};
      if (!r.ok) throw Error("地图加载失败");
      return decodeTile(await r.arrayBuffer());
    })();
    cache.set(key, result);
    if (cache.size > 48) cache.delete(cache.keys().next().value);
    try {
      return await result;
    } catch (e) {
      cache.delete(key);
      throw e;
    }
  }
  function paint(canvas, layers, x, y, z, dim) {
    const ctx = canvas.getContext("2d"),
      size = 512,
      d = canvas.width / size;
    ctx.setTransform(d, 0, 0, d, 0, 0);
    ctx.fillStyle = dim ? "#f4f4f0" : "#ecece7";
    ctx.fillRect(0, 0, size, size);
    const items = (name, cb) => {
      const layer = layers[name];
      if (!layer) return;
      for (let i = 0; i < layer.length; i++) {
        const f = layer.feature(i),
          p = f.properties;
        cb(f, p, p.class, size / f.extent);
      }
    };
    function path(f, scale) {
      const shape = new Path2D();
      for (const points of f.loadGeometry()) {
        for (let i = 0; i < points.length; i++) {
          const pt = points[i];
          if (i === 0) shape.moveTo(pt.x * scale, pt.y * scale);
          else shape.lineTo(pt.x * scale, pt.y * scale);
        }
        if (f.type === 3) shape.closePath();
      }
      return shape;
    }
    const fills = {
      park: "#c8e4c5",
      forest: "#b7dcb8",
      wood: "#b9ddb6",
      grass: "#c4e3be",
      grassland: "#c4e3be",
      meadow: "#c4e3be",
      recreation_ground: "#c5e3bf",
      garden: "#baddb3",
      stadium: "#cce4c7",
      cemetery: "#d6e6cf",
      university: "#f4ecda",
      school: "#f6eddf",
      hospital: "#f3e1df",
      industrial: "#e6e5e4",
      sand: "#f9f1d9",
      farmland: "#e8ecd2",
    };
    for (const layer of ["landuse", "landcover", "park"])
      items(layer, (f, p, k, s) => {
        const color = layer === "park" ? (k === "historic" ? "#f7e8ce" : "#bddfb9") : fills[k];
        if (f.type !== 3 || !color) return;
        ctx.fillStyle = dim ? "#e2e9de" : color;
        ctx.fill(path(f, s), "evenodd");
      });
    if (z >= 13)
      items("building", (f, p, k, s) => {
        ctx.fillStyle = dim ? "#edede9" : "#e1dfda";
        ctx.fill(path(f, s), "evenodd");
      });
    const water = dim ? "#c9dfe9" : "#a5d6ed";
    items("waterway", (f, p, k, s) => {
      ctx.strokeStyle = water;
      ctx.lineWidth = k === "river" ? 2.8 : 1.3;
      ctx.stroke(path(f, s));
    });
    items("water", (f, p, k, s) => {
      ctx.fillStyle = water;
      ctx.fill(path(f, s), "evenodd");
    });
    const classes = [
      "path",
      "track",
      "service",
      "minor",
      "tertiary",
      "secondary",
      "primary",
      "trunk",
      "motorway",
    ];
    const roads = classes.map(() => []);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    items("transportation", (f, p, k, s) => {
      const j = classes.indexOf(k);
      if (k === "rail" && p.brunnel !== "tunnel") {
        ctx.strokeStyle = "#d3d2cb";
        ctx.lineWidth = 1;
        ctx.setLineDash([5, 2]);
        ctx.stroke(path(f, s));
        ctx.setLineDash([]);
      }
      if (j < 0 || p.brunnel === "tunnel" || (z < 13 && j <= 1)) return;
      roads[j].push(path(f, s));
    });
    roads.forEach((group, j) => {
      const width =
        [0.7, 0.8, 1.1, 1.4, 2.1, 2.7, 3.2, 3.5, 4.4][j] * Math.min(2, Math.max(0.55, 1 + (z - 12) * 0.22));
      if (j >= 4) {
        ctx.strokeStyle = dim ? "#e1e1db" : j >= 7 ? "#e7d9b2" : "#dadbd4";
        ctx.lineWidth = width + 1.25;
        for (const r of group) ctx.stroke(r);
      }
      ctx.strokeStyle = j >= 7 && !dim ? "#fdf0c3" : "#fff";
      ctx.lineWidth = width;
      for (const r of group) ctx.stroke(r);
    });
    const blocked = [];
    function label(name, a, b, font, fill, weight = 450, margin = 4) {
      if (!name || name.length > 13) return false;
      ctx.font = weight + " " + font + 'px "Microsoft YaHei",sans-serif';
      const w = ctx.measureText(name).width / 2 + margin,
        h = font * 0.57 + margin;
      if (
        a < w - 1 ||
        b < h - 1 ||
        a > 512 - w + 1 ||
        b > 512 - h + 1 ||
        blocked.some((t) => Math.abs(a - t[0]) < w + t[2] && Math.abs(b - t[1]) < h + t[3])
      )
        return false;
      blocked.push([a, b, w, h]);
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.strokeStyle = "rgba(255,255,255,.88)";
      ctx.lineWidth = 3.1;
      ctx.strokeText(name, a, b);
      ctx.fillStyle = fill;
      ctx.fillText(name, a, b);
      return true;
    }
    const names = (p) => String(p["name:zh-Hans"] || p["name:zh"] || p.name || p.name_en || "");
    for (const type of ["place", "water_name", "poi"])
      items(type, (f, p, k, s) => {
        const name = names(p);
        if (!name || f.type !== 1) return;
        const pt = f.loadGeometry()[0][0],
          a = pt.x * s,
          b = pt.y * s;
        if (a < 0 || b < 0 || a > 512 || b > 512) return;
        const lng = ((x + a / 512) / 2 ** z) * 360 - 180,
          lat = (Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + b / 512)) / 2 ** z))) * 180) / Math.PI;
        if (name.length <= 60) {
          const key = name + lat.toFixed(3) + lng.toFixed(3);
          pois.set(key, { name, lat, lng });
          if (pois.size > 12000) pois.delete(pois.keys().next().value);
        }
        if (type === "place") {
          if (
            (z < 12 || k !== "city") &&
            !["neighbourhood", "hamlet", "isolated_dwelling"].includes(k) &&
            Number(p.rank || 0) < 18
          )
            label(name, a, b, ["city", "state", "town"].includes(k) ? 15 : 13, "#728783", 550, 13);
        } else if (type === "water_name") label(name, a, b, 13, "#3983a7", 500);
        else if (
          !dim &&
          (z > 12 ||
            [
              "station",
              "railway",
              "subway",
              "park",
              "museum",
              "attraction",
              "stadium",
              "university",
              "airport",
              "hospital",
              "place_of_worship",
              "library",
            ].includes(k))
        ) {
          const c = k === "park" ? "#518358" : k === "station" || k === "railway" ? "#5d7796" : "#797b77";
          if (label(name, a, b, 11.5, c, 500, 8)) {
            ctx.fillStyle = c;
            ctx.beginPath();
            ctx.arc(a - ctx.measureText(name).width / 2 - 5, b, 2.3, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      });
    items("transportation_name", (f, p, k, s) => {
      if (f.type !== 2 || !names(p) || !classes.includes(k) || z < 10) return;
      const points = f.loadGeometry()[0];
      if (!points.length) return;
      const mid = points[points.length >> 1];
      label(names(p), mid.x * s, mid.y * s, 10.5, "#959891", 400, 9);
    });
  }
  const Tiles = L.GridLayer.extend({
    createTile(coords, done) {
      const c = L.DomUtil.create("canvas", "tile"),
        { x, y } = coords,
        z = coords.z - 1;
      c.width = c.height = 1024;
      vector(x, y, z)
        .then((layers) => {
          paint(c, layers, x, y, z, muted);
          done(null, c);
        })
        .catch(() => {
          failed++;
          const ctx = c.getContext("2d");
          ctx.fillStyle = "#f0f1eb";
          ctx.fillRect(0, 0, 1024, 1024);
          ctx.strokeStyle = "#e4e8df";
          for (let i = 0; i <= 1024; i += 128) {
            ctx.strokeRect(i, 0, 1, 1024);
            ctx.strokeRect(0, i, 1024, 1);
          }
          const tip = document.querySelector("#coverage");
          if (tip) tip.hidden = false;
          done(null, c);
        });
      return c;
    },
  });
  function add(map) {
    const layer = new Tiles({
      tileSize: 512,
      maxNativeZoom: 15,
      minZoom: 3,
      maxZoom: 19,
      keepBuffer: 1,
      updateWhenIdle: true,
      updateWhenZooming: false,
    }).addTo(map);
    map.on("movestart", () => {
      failed = 0;
      const tip = document.querySelector("#coverage");
      if (tip) tip.hidden = true;
    });
    return layer;
  }
  return {
    add,
    center,
    pois,
    flip(layer) {
      muted = !muted;
      layer.redraw();
      return muted;
    },
  };
})();
