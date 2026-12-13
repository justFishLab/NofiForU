// The GLB files this pipeline produces are compressed with EXT_meshopt_compression
// (gltf-transform optimize does that by default). model-viewer's loader only wires up a
// meshopt decoder when a location is configured, and in 4.0.0 that location has to be
// a classic script that assigns a global. So:
//   1. load the UMD decoder build, which sets window.MeshoptDecoder itself
//   2. tell the element class where the decoder script lives
//   3. only then import model-viewer, so the element upgrades with the decoder ready
const decoderUrl = new URL('./meshopt_decoder.js', import.meta.url).href;

const script = document.createElement('script');
script.src = decoderUrl;
script.async = false;
document.head.appendChild(script);

await new Promise((resolve, reject) => {
  script.addEventListener('load', resolve, { once: true });
  script.addEventListener('error', reject, { once: true });
});

// model-viewer is imported after the decoder is on the page; the class then exists and
// can be given the location before any element is parsed into a load.
await import('./model-viewer.min.js');

const Ctor = customElements.get('model-viewer');
if (Ctor && typeof Ctor.setMeshoptDecoderLocation === 'function') {
  Ctor.setMeshoptDecoderLocation(decoderUrl);
}
