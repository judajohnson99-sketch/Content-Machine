---
name: ammo-physics
description: How to use ammo.js (Bullet physics compiled to JavaScript, zlib licence) for rigid bodies, collisions, ray casts, soft bodies and vehicles in a browser or Node scene. Use when a task needs physics simulation in a JS/WebGL scene. Instructions only; the library is not vendored here.
---

# ammo.js physics (instructions only)

ammo.js is a direct Emscripten port of the Bullet physics engine, so the API
mirrors Bullet C++. Source: https://github.com/kripken/ammo.js (reviewed at
c8779e6, zlib licence). The library is **not** copied into this repo by this
skill; adding it to a project is a code change that needs its own approval.

## API facts (from the upstream README)

- Everything is under `Ammo.*` (`Ammo.btVector3`, ...). Prebuilt files are `builds/ammo.js`
  and `builds/ammo.wasm.js` + `ammo.wasm.wasm`.
- Struct members use `get_` / `set_` accessors, for example
  `rayCallback.get_m_rayToWorld()`.
- Only classes listed in `ammo.idl` are exposed; others are not available.
- Operator bindings (`op_add`, `op_set`, ...) are experimental.
- Wrapped objects are native-heap objects. Follow the WebIDL-Binder rules
  (https://github.com/kripken/emscripten/wiki/WebIDL-Binder) for creating and destroying them.
- Default heap is 16 MB; a source build can raise it (`-DTOTAL_MEMORY=...`).

## Where to learn the calls

Read upstream `examples/hello_world.js` (Bullet HelloWorld in JS) first, then
`examples/webgl_demo/` (rigid bodies in a worker), `webgl_demo_terrain` (heightmap),
`webgl_demo_vehicle`, and the `webgl_demo_softbody_*` demos. Clone upstream into a scratch
directory to read them; do not run its install or build steps without approval.

## Rules

- Content Machine's render/generation path is stdlib + ffmpeg only; do not add ammo.js to it.
  Use it only inside an isolated HyperFrames scene (see the `hyperframes` skill rules: no
  `Date.now()`, unseeded randomness or timers; everything must be a function of timeline
  time, so step the simulation with a fixed timestep from the seeked frame time and seed any
  randomness).
- External assets are never fetched at render time; bundle files locally.
