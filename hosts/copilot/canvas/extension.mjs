import { loadSdk, readCanvasConfig, registerInboxCanvas } from './runtime.mjs';

const config = await readCanvasConfig();
const sdk = await loadSdk();
await registerInboxCanvas(sdk, config);
