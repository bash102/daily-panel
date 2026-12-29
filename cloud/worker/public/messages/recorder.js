/** Hands the page every slice of microphone sound as it arrives. */
class Recorder extends AudioWorkletProcessor {
  process([[samples]]) {
    if (samples) this.port.postMessage(samples);
    return true;
  }
}
registerProcessor("recorder", Recorder);
