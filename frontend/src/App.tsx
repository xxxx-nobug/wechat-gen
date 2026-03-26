import { useEffect, useState } from 'react';
import { ConfigProvider, Spin, message } from 'antd';
import type { Session } from '@supabase/supabase-js';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { supabase } from './lib/supabase';
import HomePage from './pages/HomePage';
import StudioPage from './pages/StudioPage';
import './App.css';

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [authLoading, setAuthLoading] = useState(true);

  useEffect(() => {
    if (!supabase) {
      setAuthLoading(false);
      return;
    }

    supabase.auth
      .getSession()
      .then(({ data }) => {
        setSession(data.session ?? null);
      })
      .finally(() => {
        setAuthLoading(false);
      });

    const { data: authListener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      setSession(nextSession);
    });

    return () => {
      authListener.subscription.unsubscribe();
    };
  }, []);

  const handleSignOut = async () => {
    if (!supabase) {
      return;
    }
    const { error } = await supabase.auth.signOut();
    if (error) {
      message.error(`退出失败: ${error.message}`);
      return;
    }
    message.success('已退出登录');
  };

  if (authLoading) {
    return (
      <div className="app-loading">
        <Spin size="large" />
      </div>
    );
  }

  return (
    <ConfigProvider
      theme={{
        token: {
          colorPrimary: '#1f8f72',
          colorInfo: '#1f8f72',
          colorLink: '#1f8f72',
          borderRadius: 10,
        },
      }}
    >
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<HomePage session={session} onSignOut={handleSignOut} />} />
          <Route path="/studio" element={<StudioPage session={session} onSignOut={handleSignOut} />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </ConfigProvider>
  );
}

export default App;
