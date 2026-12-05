/** 読み込み中の骨組み。カードの形だけ先に出して、待ち時間を短く感じさせる */
export default function Skeleton({ cards = 1, lines = 4, actions = 3 }: { cards?: number; lines?: number; actions?: number }) {
  return (
    <div className="sk-wrap" aria-busy="true" aria-label="読み込み中">
      {Array.from({ length: cards }, (_, c) => (
        <div key={c} className="glass sk-card">
          <span className="sk sk-meta" />
          <span className="sk sk-title" />
          {Array.from({ length: lines }, (_, i) => (
            <span key={i} className="sk sk-line" style={{ width: `${92 - ((i * 17) % 35)}%` }} />
          ))}
          {actions ? (
            <div className="sk-acts">
              {Array.from({ length: actions }, (_, i) => (
                <span key={i} className="sk sk-btn" />
              ))}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  );
}
