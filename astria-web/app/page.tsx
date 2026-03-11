"use client";
import { useEffect, useRef, useState } from "react";
import { supabase } from "../lib/supabaseClient";
import { log, apiFetch } from "../lib/logger";
import { Auth } from "@supabase/auth-ui-react";
import { ThemeSupa } from "@supabase/auth-ui-shared";
 
type Conversation = {
  id: string;
  title: string | null;
  created_at: string;
};
 
type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
};
 
export default function ChatPage() {
  const [userId, setUserId] = useState<string | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
 
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [currentConvId, setCurrentConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
 
  // 3 цэгийн цэс
  const [menuOpenId, setMenuOpenId] = useState<string | null>(null);
 
  // ChatGPT шиг доош автоматаар гүйлгэх bookmark
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
 
  const apiBase = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
 
  // ---------- Supabase auth ----------
  useEffect(() => {
    const init = async () => {
      const { data } = await supabase.auth.getUser();
      const id = data?.user?.id ?? null;
 
      setUserId(id);
      log.info("auth_user_loaded", { userId: id });
 
      setAuthLoading(false);
    };
 
    init();
 
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((_event, session) => {
      const id = session?.user?.id ?? null;
      setUserId(id);
      log.info("auth_state_change", { userId: id, event: _event });
    });
 
    return () => {
      subscription.unsubscribe();
    };
  }, []);
 
  // ---------- Conversations list ----------
  useEffect(() => {
    if (!userId) return;
    const loadConversations = async () => {
      try {
        const res = await apiFetch(`${apiBase}/conversations`, {
          headers: { "X-User-Id": userId },
        });
        if (!res.ok) return;
        const data = await res.json();
        setConversations(data);
      } catch (err) {
        log.error("Failed to load conversations", err);
      }
    };
    loadConversations();
  }, [apiBase, userId]);
 
  // ---------- Messages ----------
  const loadMessages = async (convId: string) => {
    if (!userId) return;
    setCurrentConvId(convId);
    setMenuOpenId(null);
    try {
      const res = await apiFetch(`${apiBase}/conversations/${convId}/messages`, {
        headers: { "X-User-Id": userId },
      });
      if (!res.ok) return;
      const data = await res.json();
      setMessages(data);
    } catch (err) {
      log.error("Failed to load messages", err);
    }
  };
 
  // ---------- Auto-scroll: messages өөрчлөгдөх бүрт доод тал руу ----------
  useEffect(() => {
    if (messagesEndRef.current) {
      messagesEndRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, loading]);
 
  // ---------- Send (ChatGPT шиг optimistic UI) ----------
  const handleSend = async () => {
    if (!input.trim() || !userId) return;
 
    const text = input.trim();
    setInput("");
    setLoading(true);
 
    // 1) SEND дармагц user мессежийг шууд нэмнэ
    const tempUserMsg: Message = {
      id: "temp-user-" + Date.now(),
      role: "user",
      content: text,
      created_at: new Date().toISOString(),
    };
 
    setMessages((prev) => [...prev, tempUserMsg]);
 
    try {
      const res = await apiFetch(`${apiBase}/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-User-Id": userId,
        },
        body: JSON.stringify({
          conversation_id: currentConvId,
          message: text,
        }),
      });
 
      const data = await res.json();
 
      // Backend-аас ирсэн "жижиг түүхийг" албан ёсоор тавина
      setCurrentConvId(data.conversation_id);

      setMessages((prev) => {
        const withoutTemp = prev.filter((m) => !m.id.startsWith("temp-user-"));
        return [...withoutTemp, ...(data.messages || [])];
      });
      // sidebar refresh
      /*const convRes = await apiFetch(`${apiBase}/conversations`, {
        headers: { "X-User-Id": userId },
      });
      const convData = await convRes.json();
      setConversations(convData); */
    } catch (err) {
      console.error("Failed to send message", err);
      // Алдаа гарвал түр мессежийг устгаад буцааж оруулах г.м. хийж болно
    } finally {
      setLoading(false);
    }
  };
 
  const handleNewChat = () => {
    setCurrentConvId(null);
    setMessages([]);
    setInput("");
    setMenuOpenId(null);
  };
 
  // ---------- Rename / Delete ----------
  const handleRenameConversation = async (conv: Conversation) => {
    if (!userId) return;
 
    const newTitle = window.prompt(
      "Шинэ нэр оруулна уу:",
      conv.title || "Untitled chat",
    );
    if (!newTitle || !newTitle.trim()) return;
 
    try {
      await apiFetch(`${apiBase}/conversations/${conv.id}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          "X-User-Id": userId,
        },
        body: JSON.stringify({ title: newTitle.trim() }),
      });
 
      const res = await apiFetch(`${apiBase}/conversations`, {
        headers: { "X-User-Id": userId },
      });
      const data = await res.json();
      setConversations(data);
    } catch (err) {
      log.error("Failed to rename conversation", err);
    } finally {
      setMenuOpenId(null);
    }
  };
 
  const handleDeleteConversation = async (conv: Conversation) => {
    if (!userId) return;
    const ok = window.confirm(
      `"${conv.title || "Untitled chat"}" чатыг устгах уу?`,
    );
    if (!ok) return;
 
    try {
      await apiFetch(`${apiBase}/conversations/${conv.id}`, {
        method: "DELETE",
        headers: { "X-User-Id": userId },
      });
 
      setConversations((prev) => prev.filter((c) => c.id !== conv.id));
 
      if (currentConvId === conv.id) {
        setCurrentConvId(null);
        setMessages([]);
      }
    } catch (err) {
      log.error("Failed to delete conversation", err);
    } finally {
      setMenuOpenId(null);
    }
  };
 
  const handleLogout = async () => {
    await supabase.auth.signOut();
    setUserId(null);
    setConversations([]);
    setMessages([]);
    setCurrentConvId(null);
    setMenuOpenId(null);
  };
 
  const EmptyState = () => (
<div className="h-full flex items-center justify-center text-sm text-zinc-500">
<div className="text-center">
<div className="text-lg font-semibold mb-2">
          ASTRIA AI – Guidelines Assistant
</div>
<p>Нэвтэрч орсны дараа дотоод журам, policy-гийн талаар асуугаарай.</p>
</div>
</div>
  );
 
  // ---------- Auth loading ----------
  if (authLoading) {
    return (
<div className="h-screen flex items-center justify-center bg-[#050816] text-zinc-100">
        Loading...
</div>
    );
  }
 
  // ---------- Not logged in ----------
  if (!userId) {
    return (
<div className="h-screen flex items-center justify-center bg-[#050816] text-zinc-100">
<div className="w-full max-w-md bg-zinc-900 rounded-2xl p-6 shadow-xl">
<h1 className="text-lg font-semibold mb-4 text-center">
            Sign in ASTRIA AI
</h1>
<Auth
            supabaseClient={supabase}
            appearance={{
              theme: ThemeSupa,
              className: {
                input: "bg-zinc-900 text-zinc-100 placeholder-zinc-500",
                label: "text-zinc-100",
              },
              variables: {
                default: {
                  colors: {
                    inputText: "#ffffff",
                    inputBackground: "#18181b",
                  },
                },
              },
            }}
            providers={[]}
          />
</div>
</div>
    );
  }
 
  // ---------- Logged in ----------
  return (
<div className="flex h-screen bg-[#050816] text-zinc-100">
      {/* LEFT SIDEBAR */}
<aside className="w-72 border-r border-zinc-800 flex flex-col bg-[#050816]">
<div className="px-4 pt-4 pb-3 border-b border-zinc-800 flex justify-between items-center">
<button
            onClick={handleNewChat}
            className="flex-1 flex items-center justify-center rounded-md bg-emerald-600 hover:bg-emerald-500 text-sm px-3 py-2 font-medium mr-2"
>
            + New chat
</button>
<button
            onClick={handleLogout}
            className="text-xs text-zinc-400 hover:text-zinc-200"
>
            Log out
</button>
</div>
 
        <div className="px-4 py-3 text-xs uppercase tracking-wide text-zinc-500">
          Your chats
</div>
 
        <div className="flex-1 overflow-y-auto px-2 pb-4 space-y-1">
          {conversations.map((c) => (
<div
              key={c.id}
              className={`group flex items-center rounded-md px-2 py-1 cursor-pointer ${
                currentConvId === c.id ? "bg-zinc-800" : "hover:bg-zinc-800"
              }`}
>
<button
                onClick={() => loadMessages(c.id)}
                className="flex-1 min-w-0 text-left"
>
<div className="truncate text-sm">
                  {c.title || "Untitled chat"}
</div>
<div className="text-[11px] text-zinc-500">
                  {c.created_at
                    ? new Date(c.created_at).toLocaleString()
                    : ""}
</div>
</button>
 
              <div className="relative flex-shrink-0 ml-1">
<button
                  onClick={(e) => {
                    e.stopPropagation();
                    setMenuOpenId((prev) => (prev === c.id ? null : c.id));
                  }}
                  className="px-1 text-zinc-400 hover:text-zinc-100 text-lg opacity-0 group-hover:opacity-100 transition-opacity"
                  title="More"
>
                  ⋯
</button>
                {menuOpenId === c.id && (
<div className="absolute right-0 top-6 z-20 w-32 bg-zinc-900 border border-zinc-700 rounded-md shadow-lg text-xs">
<button
                      className="w-full text-left px-3 py-2 hover:bg-zinc-800"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleRenameConversation(c);
                      }}
>
                      Rename
</button>
<button
                      className="w-full text-left px-3 py-2 text-red-400 hover:bg-zinc-800"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteConversation(c);
                      }}
>
                      Delete
</button>
</div>
                )}
</div>
</div>
          ))}
 
          {conversations.length === 0 && (
<div className="px-3 py-2 text-xs text-zinc-500">
              Одоогоор нэг ч чат байхгүй. Доор асуулт бичээд шинэ чат
              эхлүүлээрэй.
</div>
          )}
</div>
</aside>
 
      {/* MAIN CHAT */}
<main className="flex-1 flex flex-col">
<header className="h-12 border-b border-zinc-800 flex items-center px-5 text-sm text-zinc-400">
<span className="font-semibold text-zinc-100">ASTRIA AI</span>
<span className="mx-2">·</span>
<span>Guidelines Assistant</span>
</header>
 
        <div className="flex-1 overflow-y-auto px-6 py-4 space-y-4">
          {messages.length === 0 ? (
<EmptyState />
          ) : (
            messages.map((m) => (
<div
                key={m.id}
                className={`flex ${
                  m.role === "user" ? "justify-end" : "justify-start"
                }`}
>
<div
                  className={`max-w-3xl px-4 py-2 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap ${
                    m.role === "user"
                      ? "bg-emerald-600 text-white"
                      : "bg-zinc-900 text-zinc-100"
                  }`}
>
                  {m.content}
</div>
</div>
            ))
          )}
 
          {loading && (
<div className="text-xs text-zinc-500">ASTRIA бичиж байна...</div>
          )}
 
          {/* Доод bookmark – auto-scroll */}
<div ref={messagesEndRef} />
</div>
 
        <footer className="border-t border-zinc-800 px-6 py-4">
<div className="flex gap-2 items-end">
<textarea
              className="flex-1 bg-zinc-900 rounded-xl px-3 py-2 text-sm outline-none resize-none h-20 text-zinc-100 placeholder-zinc-500"
              placeholder="Асуух зүйлээ бичнэ үү..."
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSend();
                }
              }}
            />
<button
              onClick={handleSend}
              disabled={loading || !input.trim()}
              className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 disabled:cursor-not-allowed text-sm h-10 mb-2"
>
              Send
</button>
</div>
</footer>
</main>
</div>
  );
}