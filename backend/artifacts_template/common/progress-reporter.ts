/** Tells CAM Fullstack Testing what is going on, as lines like ::cft::{"type":"test.end",...} */
import type { FullConfig, FullResult, Reporter, Suite, TestCase, TestResult } from "@playwright/test/reporter";

const STATUS = { expected: "passed", unexpected: "failed", flaky: "flaky", skipped: "skipped" } as const;

export default class ProgressReporter implements Reporter {
  printsToStdio() {
    return true;
  }

  onBegin(_config: FullConfig, suite: Suite) {
    this.emit("run.begin", { total: suite.allTests().length });
  }

  onTestEnd(test: TestCase, result: TestResult) {
    // Without the first parts, which are the project and the generated file
    const title = test.titlePath().slice(3).join(" > ");
    const willRetry = test.outcome() === "unexpected" && result.retry < test.retries;
    if (willRetry && result.status !== "interrupted") return this.emit("test.retry", { title });
    this.emit("test.end", { title, status: STATUS[test.outcome()], duration_ms: result.duration });
  }

  /** Problems outside of tests, such as a file that cannot be loaded. */
  onError({ message }: { message?: string }) {
    this.emit("error", { message });
  }

  onEnd({ status }: FullResult) {
    this.emit("run.end", { status });
  }

  private emit(type: string, data: object) {
    console.log(`::cft::${JSON.stringify({ type, ...data })}`);
  }
}
