import React, { useState, useEffect } from 'react';
import {
  BookOpen,
  X,
  Search,
  Copy,
  Check,
  FileText,
  Shield,
  Layers,
  Database,
  Layout,
  ExternalLink,
} from 'lucide-react';

interface DocItem {
  id: string;
  title: string;
  filename: string;
  description: string;
}

interface DocCategory {
  category: string;
  categoryTitle: string;
  items: DocItem[];
}

interface DocsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export const DocsModal: React.FC<DocsModalProps> = ({ isOpen, onClose }) => {
  const [catalog, setCatalog] = useState<DocCategory[]>([]);
  const [selectedCategory, setSelectedCategory] = useState<string>('01-architecture');
  const [selectedDocId, setSelectedDocId] = useState<string>('tech-stack-and-architecture');
  const [docContent, setDocContent] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);

  // Fetch docs catalog on open
  useEffect(() => {
    if (!isOpen) return;

    fetch('/api/docs')
      .then((res) => res.json())
      .then((data) => {
        if (data.catalog) {
          setCatalog(data.catalog);
        }
      })
      .catch((err) => console.error('Failed to load docs catalog:', err));
  }, [isOpen]);

  // Fetch document content when selection changes
  useEffect(() => {
    if (!isOpen || !selectedDocId) return;

    setIsLoading(true);
    fetch(`/api/docs/${selectedCategory}/${selectedDocId}`)
      .then((res) => {
        if (!res.ok) throw new Error('Document not found');
        return res.json();
      })
      .then((data) => {
        setDocContent(data.content || '');
      })
      .catch((err) => {
        console.error('Doc read error:', err);
        setDocContent('# 문서를 불러올 수 없습니다.\n해당 경로에 문서가 존재하지 않습니다.');
      })
      .finally(() => {
        setIsLoading(false);
      });
  }, [isOpen, selectedCategory, selectedDocId]);

  // Close on Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isOpen) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleCopy = () => {
    navigator.clipboard.writeText(docContent);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const getCategoryIcon = (catId: string) => {
    switch (catId) {
      case '01-architecture':
        return <Layers className="w-4 h-4 text-sky-600" />;
      case '02-harness-engineering':
        return <Shield className="w-4 h-4 text-emerald-600" />;
      case '03-data-pipeline':
        return <Database className="w-4 h-4 text-indigo-600" />;
      case '04-ui-ux-guidelines':
        return <Layout className="w-4 h-4 text-amber-600" />;
      default:
        return <FileText className="w-4 h-4 text-slate-500" />;
    }
  };

  // Filter docs by search query
  const filteredCatalog = catalog.map((cat) => ({
    ...cat,
    items: cat.items.filter(
      (item) =>
        item.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
        item.description.toLowerCase().includes(searchQuery.toLowerCase()) ||
        item.id.toLowerCase().includes(searchQuery.toLowerCase())
    ),
  })).filter((cat) => cat.items.length > 0);

  // Simple clean markdown parser for display
  const renderMarkdown = (text: string) => {
    const lines = text.split('\n');
    const elements: React.ReactNode[] = [];
    let inCodeBlock = false;
    let codeBuffer: string[] = [];
    let inTable = false;
    let tableBuffer: string[] = [];

    const flushCodeBlock = (key: number) => {
      if (codeBuffer.length > 0) {
        elements.push(
          <div key={`code-${key}`} className="my-3 p-3 bg-slate-900 text-slate-100 rounded-lg text-xs font-mono overflow-x-auto leading-relaxed border border-slate-800">
            <pre>{codeBuffer.join('\n')}</pre>
          </div>
        );
        codeBuffer = [];
      }
    };

    const flushTable = (key: number) => {
      if (tableBuffer.length > 0) {
        const rows = tableBuffer.map((r) =>
          r
            .split('|')
            .filter((c, i, arr) => i > 0 && i < arr.length - 1)
            .map((c) => c.trim())
        );

        if (rows.length >= 2) {
          const header = rows[0];
          const dataRows = rows.slice(2); // Skip separator row

          elements.push(
            <div key={`table-${key}`} className="my-4 overflow-x-auto border border-slate-200 rounded-lg shadow-2xs">
              <table className="w-full text-xs text-left text-slate-700">
                <thead className="bg-slate-100/90 text-slate-900 border-b border-slate-200 font-semibold">
                  <tr>
                    {header.map((col, cIdx) => (
                      <th key={cIdx} className="px-3.5 py-2.5">
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {dataRows.map((r, rIdx) => (
                    <tr key={rIdx} className={rIdx % 2 === 0 ? 'bg-white' : 'bg-slate-50/60'}>
                      {r.map((col, cIdx) => (
                        <td key={cIdx} className="px-3.5 py-2 leading-relaxed">
                          {col}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        tableBuffer = [];
      }
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      // Code blocks
      if (line.trim().startsWith('```')) {
        if (inCodeBlock) {
          inCodeBlock = false;
          flushCodeBlock(i);
        } else {
          if (inTable) {
            inTable = false;
            flushTable(i);
          }
          inCodeBlock = true;
        }
        continue;
      }

      if (inCodeBlock) {
        codeBuffer.push(line);
        continue;
      }

      // Tables
      if (line.trim().startsWith('|') && line.trim().endsWith('|')) {
        inTable = true;
        tableBuffer.push(line);
        continue;
      } else if (inTable) {
        inTable = false;
        flushTable(i);
      }

      // Headers
      if (line.startsWith('# ')) {
        elements.push(
          <h1 key={i} className="text-xl font-bold text-slate-900 mt-4 mb-3 pb-2 border-b border-slate-200">
            {line.replace('# ', '')}
          </h1>
        );
      } else if (line.startsWith('## ')) {
        elements.push(
          <h2 key={i} className="text-base font-bold text-slate-900 mt-5 mb-2.5 flex items-center gap-2">
            {line.replace('## ', '')}
          </h2>
        );
      } else if (line.startsWith('### ')) {
        elements.push(
          <h3 key={i} className="text-sm font-semibold text-slate-800 mt-3.5 mb-1.5">
            {line.replace('### ', '')}
          </h3>
        );
      } else if (line.startsWith('> ')) {
        // Blockquote
        elements.push(
          <div key={i} className="my-2.5 pl-3.5 py-1.5 border-l-3 border-[#008e96] bg-slate-50 text-xs text-slate-600 italic rounded-r-md">
            {line.replace('> ', '')}
          </div>
        );
      } else if (line.startsWith('* ') || line.startsWith('- ') || line.startsWith('• ')) {
        // Bullet points
        const content = line.replace(/^[\*\-•]\s*/, '');
        elements.push(
          <li key={i} className="ml-4 list-disc text-xs text-slate-700 leading-relaxed my-0.5">
            {content}
          </li>
        );
      } else if (line.trim() === '---') {
        elements.push(<hr key={i} className="my-4 border-slate-200" />);
      } else if (line.trim().length > 0) {
        elements.push(
          <p key={i} className="text-xs text-slate-700 leading-relaxed my-1.5">
            {line}
          </p>
        );
      }
    }

    if (inCodeBlock) flushCodeBlock(lines.length);
    if (inTable) flushTable(lines.length);

    return elements;
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-xs p-4 sm:p-6 md:p-8 animate-in fade-in duration-150">
      <div className="flex flex-col w-full max-w-6xl h-[88vh] bg-white rounded-2xl shadow-2xl border border-slate-200 overflow-hidden">
        {/* Modal Top Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 bg-slate-50/70 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-[#008e96]/10 flex items-center justify-center text-[#008e96]">
              <BookOpen className="w-4 h-4 stroke-[2.5]" />
            </div>
            <div>
              <h2 className="text-sm font-bold text-slate-900 tracking-tight flex items-center gap-2">
                테마주 인사이트 기술 문서 라이브러리
                <span className="px-2 py-0.5 text-[10px] font-semibold text-[#008e96] bg-[#008e96]/10 rounded-full">
                  Harness Docs
                </span>
              </h2>
              <p className="text-[11px] text-slate-500">
                하네스 엔지니어링 5대 불변 규칙, 시스템 아키텍처 및 금융 데이터 파이프라인 명세
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-white hover:bg-slate-100 border border-slate-200 rounded-lg transition-colors cursor-pointer"
              title="현재 문서 복사"
            >
              {copied ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5 text-slate-500" />}
              <span>{copied ? '복사됨' : '본문 복사'}</span>
            </button>
            <button
              onClick={onClose}
              className="p-1.5 text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 rounded-lg transition-colors cursor-pointer"
              title="닫기 (Esc)"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Modal Main Body */}
        <div className="flex flex-1 overflow-hidden">
          {/* Left Navigation Sidebar */}
          <div className="w-80 border-r border-slate-200 bg-slate-50/50 flex flex-col shrink-0">
            {/* Search Input */}
            <div className="p-3 border-b border-slate-200">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="문서 제목 또는 키워드 검색..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-full pl-8 pr-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-[#008e96]"
                />
              </div>
            </div>

            {/* Document Tree Navigation */}
            <div className="flex-1 overflow-y-auto p-3 space-y-4">
              {filteredCatalog.map((cat) => (
                <div key={cat.category} className="space-y-1">
                  <div className="flex items-center gap-2 px-2 py-1 text-[11px] font-bold text-slate-500 uppercase tracking-wider">
                    {getCategoryIcon(cat.category)}
                    <span>{cat.categoryTitle}</span>
                  </div>
                  <div className="space-y-0.5">
                    {cat.items.map((item) => {
                      const isSelected = selectedCategory === cat.category && selectedDocId === item.id;
                      return (
                        <button
                          key={item.id}
                          onClick={() => {
                            setSelectedCategory(cat.category);
                            setSelectedDocId(item.id);
                          }}
                          className={`w-full text-left px-2.5 py-2 rounded-lg transition-colors cursor-pointer flex flex-col gap-0.5 ${
                            isSelected
                              ? 'bg-white text-[#008e96] font-semibold shadow-2xs border border-[#008e96]/30'
                              : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                          }`}
                        >
                          <span className="text-xs truncate">{item.title}</span>
                          <span className="text-[10px] text-slate-400 line-clamp-1">
                            {item.description}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Right Document Content Area */}
          <div className="flex-1 overflow-y-auto p-6 md:p-8 bg-white">
            {isLoading ? (
              <div className="flex flex-col items-center justify-center h-64 text-slate-400 gap-2">
                <span className="w-5 h-5 border-2 border-[#008e96] border-t-transparent rounded-full animate-spin" />
                <span className="text-xs">문서를 불러오는 중입니다...</span>
              </div>
            ) : (
              <article className="max-w-3xl mx-auto prose prose-slate text-xs">
                {renderMarkdown(docContent)}
              </article>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
