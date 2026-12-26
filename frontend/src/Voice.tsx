import { useEffect, useState, useRef } from "react";
export const languages = {
  "en-IN": "English",
  "hi-IN": "हिन्दी",
  "te-IN": "తెలుగు",
};
type Recognition = {
  lang: string;
  interimResults: boolean;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: (e: {
    results: ArrayLike<{ 0: { transcript: string }; isFinal: boolean }>;
  }) => void;
  onend: () => void;
  onerror: (e: { error: string }) => void;
};
type Constructor = new () => Recognition;
const browser = window as Window & {
  SpeechRecognition?: Constructor;
  webkitSpeechRecognition?: Constructor;
};
const errors: Record<string, string> = {
  "not-allowed":
    "Microphone permission denied. Allow access in browser settings or type.",
  "service-not-allowed": "Speech service denied.",
  "no-speech": "No speech detected. Try again or type.",
  network: "Speech service network error. Please type.",
  "audio-capture": "Microphone unavailable.",
};

export function useVoice(
  thread: string | undefined,
  text: string,
  setText: (t: string) => void,
) {
  const Recognizer =
    browser.SpeechRecognition || browser.webkitSpeechRecognition;
  const synth = window.speechSynthesis;
  const [language, select] = useState("en-IN");
  const [auto, setAuto] = useState(false);
  const [state, setState] = useState("");
  const [notice, info] = useState("");
  const [interim, show] = useState("");
  const [voices, update] = useState<SpeechSynthesisVoice[]>([]);
  const [speaking, setSpeaking] = useState(false);
  const mic = useRef<Recognition | null>(null);
  const origin = useRef(false);
  const speech = useRef<SpeechSynthesisUtterance | null>(null);
  const changed = useRef(false);
  function stop() {
    speech.current = null;
    synth?.cancel();
    setSpeaking(false);
  }
  function cancel() {
    const rec = mic.current;
    mic.current = null;
    rec?.abort();
    show("");
    setState("");
    info("");
  }
  useEffect(() => {
    const load = () => update(synth?.getVoices() ?? []);
    load();
    synth?.addEventListener("voiceschanged", load);
    return () => synth?.removeEventListener("voiceschanged", load);
  }, [synth]);
  useEffect(() => {
    origin.current = false;
    setState("");
    show("");
    info("");
    setSpeaking(false);
    return () => {
      const rec = mic.current;
      mic.current = null;
      rec?.abort();
      speech.current = null;
      synth?.cancel();
    };
  }, [thread, synth]);
  function start() {
    if (!Recognizer || mic.current) return;
    stop();
    info("");
    show("");
    try {
      const rec = new Recognizer();
      mic.current = rec;
      rec.lang = language;
      rec.interimResults = true;
      let final = "";
      const end = (message: string) => {
        if (mic.current !== rec) return;
        mic.current = null;
        show("");
        setState("");
        info(message);
      };
      rec.onerror = (e) =>
        end(errors[e.error] || "Recognition failed. You can still type.");
      rec.onresult = (e) => {
        if (mic.current !== rec) return;
        const results = Array.from(e.results);
        final = results
          .filter((x) => x.isFinal)
          .map((x) => x[0].transcript)
          .join(" ")
          .trim();
        show(results.map((x) => x[0].transcript).join(" "));
        if (results.every((x) => x.isFinal)) setState("Processing");
      };
      rec.onend = () => {
        if (mic.current !== rec) return;
        if (!final) return end(errors["no-speech"]);
        const draft = (text + " " + final).trim();
        if (draft.length > 800)
          return end("Transcript too long. Please try a shorter request.");
        origin.current = true;
        setText(draft);
        end("Review and edit before sending. Use buttons for checkout.");
      };
      setState("Listening");
      rec.start();
    } catch {
      cancel();
      info("Could not start microphone. Check permissions or type.");
    }
  }
  function speak(reply: string, lang = language) {
    if (!synth || !window.SpeechSynthesisUtterance || mic.current) return;
    stop();
    const voice =
      voices.find((v) => v.lang === lang) ||
      voices.find((v) => v.lang.split("-")[0] === lang.split("-")[0]);
    if (!voice) {
      info("No matching speech voice installed.");
      return;
    }
    const utterance = new SpeechSynthesisUtterance(reply);
    speech.current = utterance;
    utterance.lang = lang;
    utterance.voice = voice;
    utterance.onend = () => {
      if (speech.current === utterance) setSpeaking(false);
    };
    utterance.onerror = () => {
      if (speech.current === utterance) {
        setSpeaking(false);
        info("Playback unavailable.");
      }
    };
    setSpeaking(true);
    synth.speak(utterance);
  }
  const playback = !!synth && !!window.SpeechSynthesisUtterance;
  const controls = (
    <div className="voice">
      <div>
        <select
          aria-label="Response language"
          value={language}
          disabled={!!state}
          onChange={(e) => {
            stop();
            changed.current = true;
            select(e.target.value);
          }}
        >
          {Object.entries(languages).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        {playback ? (
          <>
            <button
              type="button"
              onClick={() => (speaking ? stop() : setAuto(!auto))}
              aria-pressed={auto}
            >
              {speaking
                ? "Stop speaking"
                : auto
                  ? "Auto read on"
                  : "Auto read off"}
            </button>
            {!voices.some((v) => v.lang.startsWith(language.slice(0, 2))) && (
              <small>No matching voice</small>
            )}
          </>
        ) : (
          <small>Playback unavailable</small>
        )}
        {state && (
          <button type="button" onClick={cancel}>
            Cancel listening
          </button>
        )}
      </div>
      <small role="status" aria-live="polite">
        {state ? (
          <>
            <span className="pulse">● </span>
            {state} · {interim}
          </>
        ) : (
          notice ||
          (!Recognizer
            ? "Voice input unavailable. Type below."
            : "Audio may be processed by your browser’s speech service.")
        )}
      </small>
    </div>
  );
  return {
    language,
    origin,
    auto,
    speak,
    stop,
    controls,
    playback,
    state,
    reset: () => {
      origin.current = false;
      info("");
      stop();
    },
    initial: (l: string) => {
      if (!changed.current) select(l);
    },
    button: (
      <button
        className="mic"
        type="button"
        disabled={!Recognizer || state === "Processing"}
        aria-label={state ? "Stop listening" : "Start listening"}
        onClick={() =>
          state ? (setState("Processing"), mic.current?.stop()) : start()
        }
      >
        {state ? (
          "■"
        ) : (
          <svg
            viewBox="0 0 24 24"
            width="20"
            height="20"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            aria-hidden="true"
          >
            <rect x="9" y="2" width="6" height="13" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0M12 18v4m-4 0h8" />
          </svg>
        )}
      </button>
    ),
  };
}
