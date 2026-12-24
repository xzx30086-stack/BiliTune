import React, { useCallback, useEffect, useRef, useState } from 'react';
import { CheckCircle2, Loader2, QrCode, RefreshCw, X, AlertCircle } from 'lucide-react';
import { api } from '../api';
import type { QrPollStatus } from '../types';

interface Props {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

export const QrLoginModal: React.FC<Props> = ({ open, onClose, onSuccess }) => {
  const [qrKey, setQrKey] = useState('');
  const [qrImageUrl, setQrImageUrl] = useState('');
  const [status, setStatus] = useState<QrPollStatus>('waiting_scan');
  const [message, setMessage] = useState('正在申请登录二维码…');
  const [loadingQr, setLoadingQr] = useState(false);

  const pollTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(false);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const initQr = useCallback(async () => {
    stopPolling();
    setLoadingQr(true);
    setStatus('waiting_scan');
    setMessage('正在生成二维码…');
    setQrImageUrl('');
    setQrKey('');
    try {
      const res = await api.startQrLogin();
      if (!mountedRef.current) return;
      setQrKey(res.qrcode_key);
      setQrImageUrl(res.qr_image_data_url);
      setStatus('waiting_scan');
      setMessage('请使用 B站 App 扫描二维码');
    } catch (err) {
      if (!mountedRef.current) return;
      setStatus('error');
      setMessage(err instanceof Error ? err.message : '申请二维码失败');
    } finally {
      if (mountedRef.current) {
        setLoadingQr(false);
      }
    }
  }, [stopPolling]);

  useEffect(() => {
    mountedRef.current = open;
    if (open) {
      initQr();
    } else {
      stopPolling();
    }
    return () => {
      mountedRef.current = false;
      stopPolling();
    };
  }, [open, initQr, stopPolling]);

  useEffect(() => {
    if (!open || !qrKey) return;
    if (status === 'expired' || status === 'success' || status === 'error') {
      stopPolling();
      return;
    }

    stopPolling();
    pollTimerRef.current = window.setInterval(async () => {
      try {
        const res = await api.pollQrLogin(qrKey);
        if (!mountedRef.current) return;
        setStatus(res.status);
        setMessage(res.message);
        if (res.status === 'success') {
          stopPolling();
          onSuccess();
          onClose();
        } else if (res.status === 'expired' || res.status === 'error') {
          stopPolling();
        }
      } catch {
        // 单次轮询网络抖动忽略
      }
    }, 1500);

    return () => {
      stopPolling();
    };
  }, [open, qrKey, status, stopPolling, onSuccess, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-sm overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-100 bg-slate-50/70">
          <div className="flex items-center gap-2">
            <QrCode className="w-5 h-5 text-pink-600" />
            <h3 className="text-base font-semibold text-slate-900">B站 扫码登录</h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 flex flex-col items-center text-center space-y-4">
          <div className="relative w-52 h-52 rounded-2xl border border-slate-200 bg-white flex items-center justify-center p-2 shadow-2xs">
            {loadingQr ? (
              <Loader2 className="w-8 h-8 animate-spin text-pink-500" />
            ) : qrImageUrl ? (
              <img
                src={qrImageUrl}
                alt="B站登录二维码"
                className={`w-full h-full object-contain ${
                  status === 'expired' ? 'opacity-25 blur-[1px]' : ''
                }`}
              />
            ) : (
              <AlertCircle className="w-8 h-8 text-red-400" />
            )}

            {status === 'expired' && (
              <button
                type="button"
                onClick={initQr}
                className="absolute inset-0 flex flex-col items-center justify-center bg-white/75 rounded-2xl text-pink-600 font-semibold text-xs gap-1.5 hover:bg-white/85 transition"
              >
                <RefreshCw className="w-6 h-6" />
                点击刷新二维码
              </button>
            )}
          </div>

          <div className="space-y-1">
            {status === 'waiting_confirm' ? (
              <p className="text-sm font-medium text-emerald-700 inline-flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4" /> {message}
              </p>
            ) : status === 'error' ? (
              <div className="space-y-2">
                <p className="text-xs text-red-600">{message}</p>
                <button
                  type="button"
                  onClick={initQr}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-pink-50 hover:bg-pink-100 text-pink-700 text-xs font-medium transition"
                >
                  <RefreshCw className="w-3.5 h-3.5" /> 重新生成
                </button>
              </div>
            ) : (
              <p className="text-sm font-medium text-slate-700">{message}</p>
            )}

            <p className="text-xs text-slate-400 leading-relaxed pt-1">
              Cookie 仅保存在本地，用于访问个人收藏夹、大会员无损音质及更完整的热门评论。
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};
