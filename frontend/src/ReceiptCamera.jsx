import Prose from './Prose';
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

const stop = (stream) => stream?.getTracks().forEach((track) => track.stop());

function cameraError(error) {
  if (error.name === 'NotAllowedError' || error.name === 'SecurityError')
    return 'カメラの使用が許可されていません。ブラウザと端末のカメラ設定を確認してください。';
  if (error.name === 'NotFoundError') return '使用できるカメラが見つかりません。';
  if (error.name === 'NotReadableError')
    return 'カメラを起動できません。他のアプリで使用中か確認してください。';
  return 'カメラの映像を表示できませんでした。';
}

export default function ReceiptCamera({ closeMenu, onPhoto }) {
  const dialog = useRef(null);
  const video = useRef(null);
  const session = useRef(null);
  const [status, setStatus] = useState('opening');
  const [message, setMessage] = useState('');

  function close() {
    stop(session.current?.stream);
    clearTimeout(session.current?.timer);
    session.current = null;
    if (video.current) video.current.srcObject = null;
    if (dialog.current?.open) {
      if (dialog.current.close) dialog.current.close();
      else dialog.current.removeAttribute('open');
    }
  }

  useEffect(() => {
    window.addEventListener('pagehide', close);
    return () => {
      window.removeEventListener('pagehide', close);
      close();
    };
  }, []);

  function fail(current, error) {
    if (session.current !== current) return;
    clearTimeout(current.timer);
    stop(current.stream);
    current.stream = null;
    if (video.current) video.current.srcObject = null;
    setMessage(cameraError(error));
    setStatus('error');
  }

  async function openCamera() {
    closeMenu();
    if (dialog.current.showModal) dialog.current.showModal();
    else dialog.current.setAttribute('open', '');
    if (!navigator.mediaDevices?.getUserMedia) {
      setMessage(
        'このページではプレビューを利用できません。端末の撮影か画像選択をお試しください。',
      );
      setStatus('error');
      return;
    }
    const current = {};
    session.current = current;
    setStatus('opening');
    setMessage('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: 'environment' },
          width: { ideal: 2560 },
          height: { ideal: 1920 },
        },
      });
      if (session.current !== current) return stop(stream);
      current.stream = stream;
      video.current.srcObject = stream;
      current.timer = setTimeout(() => fail(current, { name: 'PreviewTimeout' }), 10000);
      await video.current.play();
    } catch (error) {
      fail(current, error);
    }
  }

  function ready() {
    if (!session.current?.stream || !video.current.videoWidth) return;
    clearTimeout(session.current.timer);
    setStatus('ready');
  }

  function capture() {
    const current = session.current;
    const { videoWidth, videoHeight } = video.current;
    if (!current?.stream || !videoWidth || !videoHeight) return;
    setStatus('capturing');
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 3600 / Math.max(videoWidth, videoHeight));
    canvas.width = Math.round(videoWidth * scale);
    canvas.height = Math.round(videoHeight * scale);
    const context = canvas.getContext('2d');
    if (!context) return fail(current, { name: 'CaptureError' });
    try {
      context.drawImage(video.current, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(
        (blob) => {
          if (session.current !== current) return;
          if (!blob) return fail(current, { name: 'CaptureError' });
          close();
          onPhoto(new File([blob], 'receipt.jpg', { type: 'image/jpeg' }));
        },
        'image/jpeg',
        0.94,
      );
    } catch (error) {
      fail(current, error);
    }
  }

  return (
    <>
      <button type="button" onClick={openCamera}>
        カメラで撮る
      </button>
      {createPortal(
        <dialog
          ref={dialog}
          className="receipt-camera"
          aria-label="レシート撮影"
          onCancel={(event) => {
            event.preventDefault();
            close();
          }}
        >
          <h2>レシート撮影</h2>
          <video
            ref={video}
            autoPlay
            muted
            playsInline
            onLoadedData={ready}
            onPlaying={ready}
            hidden={status === 'error'}
          />
          {status === 'opening' && (
            <p role="status">
              <Prose>カメラを起動しています。許可を求められたら許可してください。</Prose>
            </p>
          )}
          {status === 'error' && (
            <p role="alert">
              <Prose>{message}</Prose>
            </p>
          )}
          <div className="receipt-camera-actions">
            <button
              type="button"
              className="primary"
              onClick={capture}
              disabled={status !== 'ready'}
            >
              撮影して登録
            </button>
            {status === 'error' && (
              <label className="receipt-upload-option">
                <span>端末の撮影画面を使う</span>
                <input
                  type="file"
                  accept="image/*"
                  capture="environment"
                  onChange={(event) => {
                    const file = event.currentTarget.files?.[0];
                    event.currentTarget.value = '';
                    if (file) {
                      close();
                      onPhoto(file);
                    }
                  }}
                />
              </label>
            )}
            <button type="button" onClick={close}>
              閉じる
            </button>
          </div>
        </dialog>,
        document.body,
      )}
    </>
  );
}
