import React from 'react';
import { ExternalLink, Calendar } from 'lucide-react';
import { NewsEvidence } from '../../types/index.js';

interface NewsTimelineProps {
  news: NewsEvidence[];
}

export const NewsTimeline: React.FC<NewsTimelineProps> = ({ news }) => {
  if (!news || news.length === 0) {
    return (
      <div className="p-6 text-center text-xs text-slate-500">
        최근 등록된 주요 사건 또는 기사 내역이 없습니다.
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {news.map((item) => (
        <article
          key={item.id}
          className="p-3.5 bg-white border border-slate-200 rounded-xl shadow-2xs space-y-2 hover:border-slate-300 transition-all"
        >
          <div className="flex items-center justify-between gap-2 text-xs text-slate-500 font-mono">
            <span className="font-semibold text-slate-700">{item.source}</span>
            <div className="flex items-center gap-1 tabular-nums">
              <Calendar className="w-3 h-3 text-slate-400" />
              <span>{item.publishedAt}</span>
            </div>
          </div>

          <h4 className="text-xs font-semibold text-slate-900 leading-snug">
            {item.title}
          </h4>

          <p className="text-xs text-slate-600 leading-relaxed line-clamp-3">
            {item.snippet}
          </p>

          {item.articleUrl && (
            <div className="pt-1 flex justify-end">
              <a
                href={item.articleUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-600 hover:text-slate-900 hover:underline"
              >
                <span>원문 기사 보기</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            </div>
          )}
        </article>
      ))}
    </div>
  );
};
