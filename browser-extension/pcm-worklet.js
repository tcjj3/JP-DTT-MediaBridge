class MediaBridgePcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.inputBuffer = [];
    this.readPosition = 0;
    this.pending = [];
    this.targetRate = 16000;
    this.frameSamples = 512;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input || input.length === 0) return true;
    for (let i = 0; i < input.length; i += 1) this.inputBuffer.push(input[i]);

    const step = sampleRate / this.targetRate;
    while (this.readPosition + 1 < this.inputBuffer.length) {
      const leftIndex = Math.floor(this.readPosition);
      const frac = this.readPosition - leftIndex;
      const left = this.inputBuffer[leftIndex] || 0;
      const right = this.inputBuffer[leftIndex + 1] ?? left;
      const sample = left + (right - left) * frac;
      const clipped = Math.max(-1, Math.min(1, sample));
      this.pending.push(Math.round(clipped < 0 ? clipped * 32768 : clipped * 32767));
      this.readPosition += step;
    }

    const consumed = Math.floor(this.readPosition);
    if (consumed > 0) {
      this.inputBuffer.splice(0, consumed);
      this.readPosition -= consumed;
    }

    while (this.pending.length >= this.frameSamples) {
      const frame = new Int16Array(this.frameSamples);
      for (let i = 0; i < this.frameSamples; i += 1) frame[i] = this.pending[i];
      this.pending.splice(0, this.frameSamples);
      this.port.postMessage(frame.buffer, [frame.buffer]);
    }
    return true;
  }
}

registerProcessor("mediabridge-pcm", MediaBridgePcmProcessor);
