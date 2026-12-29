// Turns the microphone into 16-bit samples at 16,000 a second, sent in 20 ms pieces.
class Mic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / 16000;
    this.sum = 0;
    this.count = 0;
    this.next = this.step;
    this.out = new Int16Array(320);
    this.filled = 0;
  }
  process([input]) {
    for (const value of input[0] ?? []) {
      this.sum += value;
      this.count += 1;
      if (this.count < this.next) continue;
      const sample = Math.max(-1, Math.min(1, this.sum / this.count));
      this.next += this.step - this.count;
      this.sum = this.count = 0;
      this.out[this.filled++] = sample * 32767;
      if (this.filled === 320) {
        this.port.postMessage(this.out.slice().buffer);
        this.filled = 0;
      }
    }
    return true;
  }
}
registerProcessor("mic", Mic);
