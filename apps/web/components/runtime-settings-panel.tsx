'use client';

import { useEffect, useMemo, useState } from 'react';
import type { FormEvent } from 'react';

import type { Capabilities, RuntimeSettings, RuntimeSettingsUpdate, SpeechModelSize } from '@/lib/types';

type RuntimeSettingsPanelProps = {
  settings: RuntimeSettings | null;
  capabilities: Capabilities | null;
  open: boolean;
  loading: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (payload: RuntimeSettingsUpdate) => Promise<void>;
  onInstallSpeechModel: (modelSize: SpeechModelSize) => Promise<void>;
};

function maskConfigPath(path: string): string {
  if (!path) {
    return '';
  }
  return path.replace(/([A-Za-z]:\\[^\\]+\\)(.*)/, '$1...');
}

export function RuntimeSettingsPanel({
  settings,
  capabilities,
  open,
  loading,
  onOpenChange,
  onSave,
  onInstallSpeechModel,
}: RuntimeSettingsPanelProps) {
  const [deepseekKey, setDeepseekKey] = useState('');
  const [clearDeepseekKey, setClearDeepseekKey] = useState(false);
  const [semanticScholarKey, setSemanticScholarKey] = useState('');
  const [clearSemanticScholarKey, setClearSemanticScholarKey] = useState(false);
  const [relatedPapersEnabled, setRelatedPapersEnabled] = useState(false);
  const [scholarlySearchEnabled, setScholarlySearchEnabled] = useState(false);
  const [unpaywallEmail, setUnpaywallEmail] = useState('');
  const [speechModelSize, setSpeechModelSize] = useState<SpeechModelSize>('tiny.en');
  const [dataDir, setDataDir] = useState('');
  const [installingSpeechModel, setInstallingSpeechModel] = useState(false);

  useEffect(() => {
    if (!settings) {
      return;
    }
    setDeepseekKey('');
    setClearDeepseekKey(false);
    setSemanticScholarKey('');
    setClearSemanticScholarKey(false);
    setRelatedPapersEnabled(settings.related_papers_enable_network);
    setScholarlySearchEnabled(settings.scholarly_search_enable_network);
    setUnpaywallEmail(settings.unpaywall_email);
    setSpeechModelSize(settings.speech_model_size);
    setDataDir(settings.data_dir);
  }, [settings]);

  const statusLine = useMemo(() => {
    if (!settings) {
      return '正在读取本地配置...';
    }
    const apiStatus = settings.deepseek_configured ? `DeepSeek 已配置 (${settings.deepseek_key_masked})` : 'DeepSeek 未配置';
    const speechStatus = capabilities?.faster_whisper_available
      ? `语音评分已安装 (${capabilities.model_size || settings.speech_model_size})`
      : '语音评分未安装';
    return `${apiStatus} · ${speechStatus}`;
  }, [capabilities, settings]);

  if (!settings) {
    return (
      <section className="runtime-settings-panel">
        <div className="runtime-settings-header">
          <div>
            <h2>设置</h2>
            <p>{statusLine}</p>
          </div>
        </div>
      </section>
    );
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await onSave({
      deepseek_api_key: deepseekKey.trim() || undefined,
      clear_deepseek_api_key: clearDeepseekKey,
      related_papers_enable_network: relatedPapersEnabled,
      scholarly_search_enable_network: scholarlySearchEnabled,
      semantic_scholar_api_key: semanticScholarKey.trim() || undefined,
      clear_semantic_scholar_api_key: clearSemanticScholarKey,
      unpaywall_email: unpaywallEmail.trim(),
      speech_model_size: speechModelSize,
      data_dir: dataDir.trim() || undefined,
    });
    setDeepseekKey('');
    setClearDeepseekKey(false);
    setSemanticScholarKey('');
    setClearSemanticScholarKey(false);
  }

  async function handleInstallSpeechModel() {
    setInstallingSpeechModel(true);
    try {
      await onInstallSpeechModel(speechModelSize);
    } finally {
      setInstallingSpeechModel(false);
    }
  }

  return (
    <section className={`runtime-settings-panel ${open ? 'is-open' : ''}`}>
      <div className="runtime-settings-header">
        <div>
          <h2>设置</h2>
          <p>{statusLine}</p>
        </div>
        <button type="button" className="ghost small-button" onClick={() => onOpenChange(!open)}>
          {open ? '收起设置' : '打开设置'}
        </button>
      </div>

      {open ? (
        <form className="runtime-settings-form" onSubmit={handleSubmit}>
          <section className="runtime-settings-block">
            <h3>账号与搜索</h3>
            <label className="field-label">DeepSeek API Key</label>
            <input
              type="password"
              value={deepseekKey}
              onChange={(event) => setDeepseekKey(event.target.value)}
              placeholder={settings.deepseek_configured ? settings.deepseek_key_masked : '输入后保存'}
              autoComplete="off"
            />
            <label className="checkbox-row">
              <input type="checkbox" checked={clearDeepseekKey} onChange={(event) => setClearDeepseekKey(event.target.checked)} />
              <span>清除已保存的 DeepSeek Key</span>
            </label>

            <div className="runtime-toggle-row">
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={relatedPapersEnabled}
                  onChange={(event) => setRelatedPapersEnabled(event.target.checked)}
                />
                <span>启用相似论文网络检索</span>
              </label>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={scholarlySearchEnabled}
                  onChange={(event) => setScholarlySearchEnabled(event.target.checked)}
                />
                <span>启用外部学术搜索</span>
              </label>
            </div>

            <label className="field-label">Semantic Scholar API Key</label>
            <input
              type="password"
              value={semanticScholarKey}
              onChange={(event) => setSemanticScholarKey(event.target.value)}
              placeholder={settings.semantic_scholar_configured ? settings.semantic_scholar_key_masked : '可选'}
              autoComplete="off"
            />
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={clearSemanticScholarKey}
                onChange={(event) => setClearSemanticScholarKey(event.target.checked)}
              />
              <span>清除已保存的 Semantic Scholar Key</span>
            </label>

            <label className="field-label">Unpaywall Email</label>
            <input
              type="email"
              value={unpaywallEmail}
              onChange={(event) => setUnpaywallEmail(event.target.value)}
              placeholder="you@example.com"
              autoComplete="email"
            />
          </section>

          <section className="runtime-settings-block">
            <h3>语音评分</h3>
            <div className="runtime-status-card">
              <p>{capabilities?.faster_whisper_available ? '语音评分模块已安装。' : '语音评分模块未安装。可在设置中安装 tiny.en / small 模型。'}</p>
              <p className="muted">
                {capabilities?.model_label || settings.speech_model_size}
              </p>
            </div>
            <label className="field-label">模型大小</label>
            <select value={speechModelSize} onChange={(event) => setSpeechModelSize(event.target.value as SpeechModelSize)}>
              {settings.speech_model_options.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <p className="speech-copy">{settings.speech_model_options.find((item) => item.value === speechModelSize)?.label}</p>
            <div className="runtime-model-help">
              <span>一键安装会联网下载所选模型，模型只保存到本机数据目录，不会上传论文或音频。</span>
              <button
                type="button"
                className="small-button"
                disabled={loading || installingSpeechModel}
                onClick={handleInstallSpeechModel}
              >
                {installingSpeechModel ? '正在安装模型...' : `安装 ${speechModelSize} 模型`}
              </button>
              <code>{capabilities?.models_dir || settings.models_dir}</code>
            </div>
          </section>

          <section className="runtime-settings-block">
            <h3>数据目录</h3>
            <label className="field-label">当前数据目录</label>
            <input type="text" value={dataDir} onChange={(event) => setDataDir(event.target.value)} />
            <p className="speech-copy">默认使用 AppData 下的 PaperTool。当前配置文件：{maskConfigPath(settings.config_file)}</p>
            <div className="runtime-path-grid">
              <div>
                <span>PDF</span>
                <strong>{maskConfigPath(settings.paper_dir)}</strong>
              </div>
              <div>
                <span>音频</span>
                <strong>{maskConfigPath(settings.audio_dir)}</strong>
              </div>
              <div>
                <span>缓存</span>
                <strong>{maskConfigPath(settings.cache_dir)}</strong>
              </div>
              <div>
                <span>模型</span>
                <strong>{maskConfigPath(settings.models_dir)}</strong>
              </div>
            </div>
          </section>

          <button type="submit" disabled={loading}>
            {loading ? '保存中...' : '保存设置'}
          </button>
        </form>
      ) : null}
    </section>
  );
}
