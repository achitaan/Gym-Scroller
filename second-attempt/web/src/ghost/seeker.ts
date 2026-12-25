/**
 * Runs one seek at a time and keeps only the newest request made meanwhile, so a fast scrub never queues up.
 * `settled` fires only for a target whose every part has arrived: a mismatched pair is never announced.
 */
export class Seeker<T> {
  private busy = false;
  private next: { v: T } | null = null;
  private epoch = 0;
  private idle: (() => void)[] = [];
  constructor(private readonly perform: (target: T) => Promise<unknown>, private readonly settled: (target: T) => void,
    private readonly failed: (e: unknown) => void = () => {}) {}

  request(target: T) { this.next = { v: target }; if (!this.busy) void this.run(); }

  /** Drop what is pending; a seek under way finishes silently. */
  cancel() { this.epoch++; this.next = null; }

  whenIdle(): Promise<void> { return this.busy ? new Promise((r) => this.idle.push(r)) : Promise.resolve(); }

  private async run() {
    this.busy = true;
    while (this.next) {
      const { v } = this.next, epoch = this.epoch;
      this.next = null;
      try {
        await this.perform(v);
        if (epoch === this.epoch) this.settled(v);
      } catch (e) { if (epoch === this.epoch) this.failed(e); }
    }
    this.busy = false;
    this.idle.splice(0).forEach((r) => r());
  }
}
