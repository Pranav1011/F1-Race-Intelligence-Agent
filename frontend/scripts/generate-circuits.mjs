// Usage: node scripts/generate-circuits.mjs /path/to/f1-circuits
// Source: https://github.com/bacinger/f1-circuits (MIT). The checked-in
// projection lets the homepage work offline, without a map service.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import assert from "node:assert/strict";

const source = process.argv[2];
const read = (file) => readFileSync(join(source, file), "utf8");
const radians = Math.PI / 180;

function project(id, angle) {
  const [feature] = JSON.parse(read("circuits/" + id + ".geojson")).features;
  const { coordinates } = feature.geometry;
  assert.deepEqual(coordinates[0], coordinates.at(-1), "Open circuit");
  const [lon, lat] = coordinates[0];
  // Local tangent plane in metres, north up, then rotate for display.
  const scale = 6371000 * radians;
  const c = Math.cos(angle * radians),
    s = Math.sin(angle * radians);
  const points = coordinates.map(([x, y]) => {
    const east = (x - lon) * Math.cos(lat * radians) * scale;
    const south = (lat - y) * scale;
    return [east * c - south * s, east * s + south * c];
  });
  const distance = [0];
  for (let i = 1; i < points.length; i++) {
    const [x, y] = points[i],
      [a, b] = points[i - 1];
    distance.push(distance[i - 1] + Math.hypot(x - a, y - b));
  }
  const length = distance.at(-1);
  assert(Math.abs(length - feature.properties.length) < 20, "Check GP layout");
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]);
  const left = Math.min(...xs),
    top = Math.min(...ys);
  const zoom = Math.min(
    360 / (Math.max(...xs) - left),
    194 / (Math.max(...ys) - top),
  );
  const xy = points.map(([x, y]) => [
    +(195 + (x - (left + Math.max(...xs)) / 2) * zoom).toFixed(2),
    +(112 + (y - (top + Math.max(...ys)) / 2) * zoom).toFixed(2),
  ]);
  const [x, y] = xy[0];
  const heading = Math.atan2(xy[1][1] - y, xy[1][0] - x) / radians;
  const path =
    "M" +
    xy
      .slice(0, -1)
      .map((p) => p.join(","))
      .join(" ") +
    "Z";
  return {
    path,
    start: "translate(" + x + " " + y + ") rotate(" + heading.toFixed(2) + ")",
  };
}

const tracks = {
  Monza: project("it-1922", -95),
  Suzuka: project("jp-1962", 0),
};
writeFileSync(
  new URL("../components/chat/circuits.json", import.meta.url),
  JSON.stringify(tracks, null, 2) + "\n",
);
writeFileSync(
  new URL("../public/circuit-license.txt", import.meta.url),
  "Monza and Suzuka circuit coordinates from https://github.com/bacinger/f1-circuits\n" +
    "circuits/it-1922.geojson and circuits/jp-1962.geojson, projected and rotated for display.\n\n" +
    read("LICENSE.md"),
);
