import { useState } from 'react';
import { BookOpen, Check, Clipboard } from 'lucide-react';

const repo = 'https://github.com/Devliang24/drun';

function Sample({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return <div className="code-block">
    <div className="code-toolbar">
      <span>Shell</span>
      <button className="icon-button" aria-label="Copy commands" onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1400);
      }}>{copied ? <Check size={16} /> : <Clipboard size={16} />}</button>
    </div>
    <pre><code>{text}</code></pre>
  </div>;
}

export function EnglishGuide() {
  return <main className="english-guide" lang="en">
    <article className="article">
      <div className="article-hero">
        <BookOpen size={30} />
        <p className="eyebrow">Drun · Python 3.10+</p>
        <h1>Test an API with YAML</h1>
        <p>Run three checks on your machine. Read the HTML report or give an agent the exact step that failed.</p>
      </div>
      <section className="article-section">
        <h2>Run the local demo</h2>
        <p>Start with an isolated Python environment. The demo uses a temporary server on your computer. No API key is required.</p>
        <Sample text={`git clone ${repo}.git
cd drun
python -m pip install -e .
python examples/demo.py --report demo.html`} />
        <p>Look for an intentional mismatch on line 5. The script restores the check in a temporary file. Open demo.html to see the three passing cases.</p>
      </section>
      <section className="article-section">
        <h2>Follow the requests</h2>
        <p>The health check expects a 200 response and a ready state. The workflow extracts a job ID and polls until the second read returns done. The chat example checks for text and a final stream event.</p>
        <a className="text-link" href={repo + '/tree/main/examples'}>View the YAML files →</a>
      </section>
      <section className="article-section">
        <h2>Inspect a plan with an agent</h2>
        <Sample text={`drun schema --json
drun c examples --json
drun r examples -env-file examples/demo.env -dry-run --json -secrets mask`} />
        <p>Expect three case instances and zero HTTP requests. On a real run, check the exit code and outcome. Use source_file and source_line to locate failed expectations. Compare the actual response with the API contract before editing a test.</p>
      </section>
      <section className="article-section">
        <h2>Upgrade from earlier versions</h2>
        <p>Version 10 removed repeat and retry_backoff. Use config.parameters to repeat work for each input. Use retry for failures only. A value of 3 permits four attempts. A retry object with max set to 3 permits three attempts. Confirm a write is safe to retry before enabling retries.</p>
        <a className="text-link" href={repo + '#common-patterns'}>CLI, YAML and CI examples →</a>
      </section>
    </article>
  </main>;
}
