import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, Braces, BrainCircuit, Check, CheckCircle2, ChevronRight, Code2, Database, FileCode2, Github, Layers3, Play, ScanSearch, ShieldCheck, Sparkles, WandSparkles, X } from 'lucide-react'
import { PublicHeader } from '../components/Layout'
import BrandMark from '../components/BrandMark'
import { useScrollReveal } from '../hooks/useScrollReveal'

const HERO_BACKDROPS = [
  '/images/ai-debugging-hero.webp',
  '/images/hero-bg-2.svg',
  '/images/hero-bg-3.svg',
  '/images/hero-bg-4.svg',
]

const features = [
  { icon: ScanSearch, title: 'Hybrid bug detection', text: 'Python AST, Tree-sitter (Java/C++), and trained 3-language ML + CodeBERT inferencing merge into one ranked report.', color: 'violet', href: '/analyzer', linkLabel: 'Run an analysis' },
  { icon: WandSparkles, title: 'Verified auto-repair', text: 'Generate deterministic re-parsed patches and CodeT5 repairs with before/after diffs and developer review.', color: 'blue', href: '/history', linkLabel: 'See real reports' },
  { icon: BrainCircuit, title: 'Explanations & PDF reports', text: 'Understand the root cause, impact, and fix step—and export full multi-page PDF or Markdown reports.', color: 'pink', href: '/about', linkLabel: 'How it works' },
  { icon: ShieldCheck, title: 'Security built in', text: 'Detect SQLi, SSRF, ReDoS, insecure deserialization, weak crypto, buffer overflows, and unchecked malloc().', color: 'green', href: '/project', linkLabel: 'Scan project ZIP' },
]

export default function Landing() {
  const [demoOpen, setDemoOpen] = useState(false)
  const [heroSlide, setHeroSlide] = useState(0)
  useScrollReveal('landing')

  useEffect(() => {
    const timer = setInterval(() => {
      setHeroSlide((current) => (current + 1) % HERO_BACKDROPS.length)
    }, 3500)
    return () => clearInterval(timer)
  }, [])

  useEffect(() => {
    if (!demoOpen) return undefined
    const previousOverflow = document.body.style.overflow
    const closeOnEscape = (event) => { if (event.key === 'Escape') setDemoOpen(false) }
    document.addEventListener('keydown', closeOnEscape)
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', closeOnEscape)
      document.body.style.overflow = previousOverflow
    }
  }, [demoOpen])

  return <div className="landing">
    <PublicHeader />
    <main className="page-transition-stage">
      <section className="hero section-pad">
        <div className="hero-backdrop-stack" aria-hidden="true">
          {HERO_BACKDROPS.map((src, index) => (
            <div
              key={src}
              className={`hero-backdrop-slide${index === heroSlide ? ' active' : ''}`}
              style={{ backgroundImage: `url('${src}')` }}
            />
          ))}
          <div className="hero-backdrop-scrim" />
        </div>
        <div className="hero-grid-bg" />
        <div className="hero-copy">
          <div className="hero-kicker"><span><Sparkles /></span> Transparent AI for better software <ChevronRight /></div>
          <h1>From broken code<br />to <span className="gradient-text">clear answers.</span></h1>
          <p>Detect syntax, runtime, logic, and security defects across Python, Java, and C++. Get precise locations, practical explanations, and reviewable fixes in one intelligent workspace.</p>
          <div className="hero-actions"><Link to="/analyzer" className="btn btn-primary btn-lg">Explore <ArrowRight /></Link><button type="button" className="btn btn-secondary btn-lg" onClick={() => setDemoOpen(true)}><Play /> Demo Video</button></div>
          <div className="hero-trust"><span><CheckCircle2 /> No code execution on host</span><span><CheckCircle2 /> Real model state</span><span><CheckCircle2 /> Open workflow</span></div>
        </div>
        <div className="hero-slide-dots" role="tablist" aria-label="Hero showcase slides">
          {HERO_BACKDROPS.map((src, index) => (
            <button
              key={src}
              type="button"
              role="tab"
              aria-selected={index === heroSlide}
              aria-label={`Slide ${index + 1}`}
              className={index === heroSlide ? 'active' : ''}
              onClick={() => setHeroSlide(index)}
            />
          ))}
        </div>
      </section>

      <section className="language-strip scroll-reveal reveal-left"><span>BUILT FOR THE LANGUAGES YOU SHIP</span><div><b><i className="lang-py" />Python</b><b><i className="lang-java" />Java</b><b><i className="lang-cpp" />C++</b><b><i className="lang-js" />JavaScript</b><b><i className="lang-ast" />AST + Tree-sitter</b></div></section>

      <section className="section-pad feature-section" id="features">
        <div className="section-heading centered scroll-reveal reveal-3d"><div className="eyebrow">A COMPLETE DEBUGGING LOOP</div><h2>More than an error message.<br /><span>A path to the right fix.</span></h2><p>Every finding connects detection, explanation, repair, and feedback—without hiding how the answer was produced.</p></div>
        <div className="feature-grid">{features.map(({ icon: Icon, title, text, color, href, linkLabel }, idx) => <article className={`feature-card scroll-reveal ${idx % 2 === 0 ? 'reveal-left' : 'reveal-right'}`} key={title}><div className={`feature-icon feature-${color}`}><Icon /></div><h3>{title}</h3><p>{text}</p><Link to={href}>{linkLabel} <ArrowRight /></Link></article>)}</div>
      </section>

      <section className="section-pad workflow-section" id="workflow">
        <div className="section-heading scroll-reveal reveal-left"><div className="eyebrow">HOW IT WORKS</div><h2>One pipeline. <span>Every layer accountable.</span></h2><p>The interface always distinguishes tool findings, deterministic patches, model inference, and fallback text.</p></div>
        <div className="workflow-grid">
          {[['01', 'Submit source', 'Paste, drag, or upload UTF-8 source with a 1 MB safety limit.', FileCode2], ['02', 'Analyze in layers', 'Language detection, parsers, linters, and configured AI models produce findings.', Layers3], ['03', 'Review & repair', 'Compare before and after, inspect exact lines, then accept or reject the patch.', Code2], ['04', 'Improve responsibly', 'Only separately reviewed feedback becomes eligible for future fine-tuning.', Database]].map(([number, title, text, Icon], index) => <div className="workflow-step scroll-reveal reveal-3d" key={number}><span className="step-number" aria-hidden="true">{number}</span><div className="step-icon"><Icon /></div><h3>{title}</h3><p>{text}</p>{index < 3 && <ChevronRight className="step-arrow" />}</div>)}
        </div>
      </section>

      <section className="section-pad tech-section" id="technology">
        <div className="tech-panel scroll-reveal reveal-3d">
          <div className="tech-copy"><div className="eyebrow">GENUINE ML, CLEAR FALLBACKS</div><h2>Real models when configured.<br /><span>Honest answers when they’re not.</span></h2><p>Fine-tune Microsoft CodeBERT for five-class classification and CodeT5 for sequence-to-sequence repair. Add StarCoder2 for generated explanations on suitable hardware.</p><ul><li><Check /> Real training logs and saved checkpoints</li><li><Check /> Held-out precision, recall, F1, and confusion matrices</li><li><Check /> No invented accuracy, downloads, or model output</li></ul><Link to="/analyzer" className="btn btn-secondary">Open Code Analyzer <ArrowRight /></Link></div>
          <div className="pipeline-visual"><div className="pipeline-node"><FileCode2 /><span>Source code<small>Python · Java · C++</small></span></div><i /><div className="pipeline-node"><Braces /><span>Preprocessing<small>AST · Tree-sitter · CWE rules</small></span></div><i /><div className="pipeline-row"><div className="pipeline-node accent"><BrainCircuit /><span>3-Lang ML<small>Security &amp; Defect</small></span></div><div className="pipeline-node accent"><Sparkles /><span>CodeBERT v14<small>Colab 5-class</small></span></div><div className="pipeline-node accent"><WandSparkles /><span>CodeT5 v7<small>Verified repair</small></span></div></div><i /><div className="pipeline-node success"><CheckCircle2 /><span>Structured report<small>Ranked · PDF · reviewable</small></span></div></div>
        </div>
      </section>

      <section className="section-pad"><div className="cta-panel scroll-reveal reveal-right"><div><div className="eyebrow">READY TO DEBUG DIFFERENTLY?</div><h2>Give every error a clear next step.</h2><p>Start with the working static engine. Enable pretrained models as your hardware and datasets allow.</p></div><Link to="/analyzer" className="btn btn-light btn-lg">Open Code Analyzer <ArrowRight /></Link></div></section>
    </main>
    {demoOpen && <div className="demo-backdrop" role="presentation" onClick={(event) => { if (event.target === event.currentTarget) setDemoOpen(false) }}>
      <div className="demo-dialog" role="dialog" aria-modal="true" aria-label="DebugMind AI demo video">
        <button type="button" className="demo-close" aria-label="Close demo video" autoFocus onClick={() => setDemoOpen(false)}><X /></button>
        <video controls autoPlay muted playsInline preload="metadata" src="/videos/debugmind-demo.webm">Your browser does not support the demo video.</video>
      </div>
    </div>}
    <footer className="public-footer"><div><PublicHeaderBrand /><p>AI-powered software debugging and detection.<br />Muzamil Iqbal · Asma Arif · Areesha Akram<br />University of Narowal · BS Computer Science · 5th Semester</p></div><div><strong>Product</strong><Link to="/analyzer">Code Analyzer</Link><Link to="/dashboard">Dashboard</Link><Link to="/history">History</Link></div><div><strong>Workspace</strong><Link to="/project">Project Upload</Link><Link to="/register">Create Account</Link>{/* <Link to="/training">Model Training</Link><Link to="/datasets">Dataset Management</Link><a href={docsUrl} target="_blank" rel="noreferrer">API Documentation</a> */}</div><div><strong>Project</strong><Link to="/about">Methodology</Link><Link to="/about">Security</Link><a href="https://github.com/microsoft/CodeBERT" target="_blank" rel="noreferrer">CodeBERT <Github /></a></div><small>© 2026 DebugMind AI · Academic machine learning project</small></footer>
  </div>
}

function PublicHeaderBrand() { return <span className="brand"><BrandMark size={34} /><span>DebugMind <b>AI</b></span></span> }
