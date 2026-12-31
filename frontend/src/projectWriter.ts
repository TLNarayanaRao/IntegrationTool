// Sends one project to storage, one write after the other, so each sends the revision the previous one returned.
export type StoredProject = { id: string; body: string };
export type ProjectWriteOptions = { autosave?: boolean; revision?: string };
type Send<R> = (id: string, body: string, options: ProjectWriteOptions) => Promise<R>;

export class ProjectWriter<R extends { ok: boolean }> {
  private queue: Promise<unknown> = Promise.resolve();
  private waiting = 0;
  /** What storage holds once every write asked for so far has finished. */
  private expected: StoredProject | null;
  constructor(private send: Send<R>, private last: StoredProject | null) { this.expected = last; }

  /** What storage holds now, as far as this window knows. */
  get stored() { return this.last; }
  set stored(value: StoredProject | null) {
    this.last = value;
    if (!this.waiting) this.expected = value;
  }
  /** True when storage has, or is about to get, exactly this project. A write that is still
   * under way counts: an Undo during it must be written too, or storage keeps the undone edit. */
  upToDate(id: string, body: string) { return this.expected?.id === id && this.expected.body === body; }

  write(id: string, body: string, options: ProjectWriteOptions = {}): Promise<R> {
    const wanted = this.expected = { id, body };
    this.waiting++;
    const write = this.queue.then(() => this.send(id, body, options)).then(response => {
      if (response.ok) this.last = wanted;
      return response;
    }).finally(() => {
      this.waiting--;
      if (this.expected === wanted && this.last !== wanted) this.expected = this.last;
    });
    this.queue = write.catch(() => {});
    return write;
  }
  /** Resolves when the writes asked for so far have finished. */
  finished(): Promise<unknown> { return this.queue; }
}

/** One write that waits for a pause in the edits. */
export class DelayedWrite {
  private timer: ReturnType<typeof setTimeout> | null = null;
  private action: (() => void) | null = null;
  constructor(private delay = 700) {}
  schedule(action: () => void) {
    this.cancel();
    this.action = action;
    this.timer = setTimeout(() => this.flush(), this.delay);
  }
  cancel() {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null; this.action = null;
  }
  /** Writes now what was still waiting, for example because the project tab is closed. */
  flush() {
    const action = this.action;
    this.cancel();
    action?.();
  }
}
