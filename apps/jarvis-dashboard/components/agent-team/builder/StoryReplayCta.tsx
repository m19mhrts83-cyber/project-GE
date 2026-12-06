"use client";

import Icon from "./Icons";
import { STORY_PLAY_EVENT } from "./FlowStory";

/**
 * 仕上げの振り返り: 試運転中・動いている社員のページの上の方に出す「流れを再生で振り返る」。
 * 押すと、下の「流れを再生」まで送って最初から再生する。
 */
export default function StoryReplayCta({ stageWord }: { stageWord: string }) {
  return (
    <div className="ap-replay">
      <span className="ap-replay-tag">仕上げの振り返り</span>
      <span className="ap-replay-text">{stageWord}の社員です。きっかけから報告までを通しで見て、思った通りに動いているか確かめられます。</span>
      <button type="button" className="ap-replay-btn" onClick={() => window.dispatchEvent(new Event(STORY_PLAY_EVENT))}>
        <Icon name="play" size={16} />
        流れを再生で振り返る
      </button>
    </div>
  );
}
