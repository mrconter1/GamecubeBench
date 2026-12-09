-- BizHawk side of RealtimeGameBench (SNES and other non-GameCube systems).
-- Same job as dolphin_bridge.py: own the game clock, apply timed holds every
-- frame (rules 4-7), capture a frame when the model is free (rule 3), record a
-- human player's input, read the scoring counter. Talks to the harness over
-- BizHawk's comm socket ("<length> <json>" both ways).

----------------------------------------------------------------- tiny JSON
local json = {}
local function skip(s, i) return s:find("[^ \t\r\n]", i) or #s + 1 end
local decode_value
local function decode_string(s, i)
  local out, j = {}, i + 1
  while true do
    local c = s:sub(j, j)
    if c == '"' then return table.concat(out), j + 1 end
    if c == "\\" then
      local e = s:sub(j + 1, j + 1)
      local map = { n = "\n", t = "\t", r = "\r", b = "\b", f = "\f", ['"'] = '"', ["\\"] = "\\", ["/"] = "/" }
      if e == "u" then
        local code = tonumber(s:sub(j + 2, j + 5), 16)
        out[#out + 1] = code < 128 and string.char(code) or "?"
        j = j + 6
      else
        out[#out + 1] = map[e] or e
        j = j + 2
      end
    else
      out[#out + 1] = c
      j = j + 1
    end
  end
end
decode_value = function(s, i)
  i = skip(s, i)
  local c = s:sub(i, i)
  if c == "{" then
    local t = {}
    i = skip(s, i + 1)
    if s:sub(i, i) == "}" then return t, i + 1 end
    while true do
      local k; k, i = decode_string(s, skip(s, i))
      i = skip(s, i) + 1 -- ':'
      t[k], i = decode_value(s, i)
      i = skip(s, i)
      local d = s:sub(i, i)
      i = i + 1
      if d == "}" then return t, i end
    end
  elseif c == "[" then
    local t = {}
    i = skip(s, i + 1)
    if s:sub(i, i) == "]" then return t, i + 1 end
    while true do
      t[#t + 1], i = decode_value(s, i)
      i = skip(s, i)
      local d = s:sub(i, i)
      i = i + 1
      if d == "]" then return t, i end
    end
  elseif c == '"' then return decode_string(s, i)
  elseif s:sub(i, i + 3) == "true" then return true, i + 4
  elseif s:sub(i, i + 4) == "false" then return false, i + 5
  elseif s:sub(i, i + 3) == "null" then return nil, i + 4
  else
    local num = s:match("^-?[%d%.eE+-]+", i)
    return tonumber(num), i + #num
  end
end
function json.decode(s) return (decode_value(s, 1)) end
local function esc(s) return (tostring(s):gsub('[%c"\\]', function(ch) return string.format("\\u%04x", ch:byte()) end)) end
function json.encode(v)
  local t = type(v)
  if t == "table" then
    if #v > 0 or next(v) == nil then
      local parts = {}
      for _, x in ipairs(v) do parts[#parts + 1] = json.encode(x) end
      if #parts > 0 or next(v) == nil then return "[" .. table.concat(parts, ",") .. "]" end
    end
    local parts = {}
    for k, x in pairs(v) do parts[#parts + 1] = '"' .. esc(k) .. '":' .. json.encode(x) end
    return "{" .. table.concat(parts, ",") .. "}"
  elseif t == "string" then return '"' .. esc(v) .. '"'
  elseif t == "number" then return string.format("%.6g", v)
  elseif t == "boolean" then return tostring(v)
  else return "null" end
end

----------------------------------------------------------------- state
local BUTTONS = { "A", "B", "X", "Y", "L", "R", "Start", "Select", "Up", "Down", "Left", "Right" }
local cfg = { frame_ms = 1000 / 60.0988, human = false, run_dir = "." }
local held, sticks, schedule = {}, { MAIN = { 0, 0 } }, {}
local want_frame, last_input, last_counter = false, nil, nil
local timer_end_ms = nil

local function now_ms() return emu.framecount() * cfg.frame_ms end
local function send(t) comm.socketServerSend(json.encode(t)) end
local function log(msg)
  local f = io.open(cfg.run_dir .. "/bridge.log", "a")
  if f then f:write(os.date("%H:%M:%S ") .. msg .. "\n"); f:close() end
end

local function held_summary()
  local out = {}
  for b, since in pairs(held) do out[b] = math.floor(since) end
  return out
end

----------------------------------------------------------------- rules 4-7
local function accept_actions(actions, answer_id, relative)
  local now = now_ms()
  local new, dropped = {}, 0
  local function at(v) v = tonumber(v) or now; if relative then v = v + now end; return v end
  for _, a in ipairs(actions or {}) do
    if a.hold then
      local s, e = at(a.from), a.to and at(a.to)
      if e and e <= now then dropped = dropped + 1 else
        new[#new + 1] = { math.max(s, now), "press", a.hold }
        if e then new[#new + 1] = { e, "release", a.hold } end
      end
    elseif a.release then
      new[#new + 1] = { math.max(at(a.at), now), "release", a.release }
    elseif a.stick then
      local s, e = at(a.from), a.to and at(a.to)
      if e and e <= now then dropped = dropped + 1 else
        local x = math.max(-1, math.min(1, tonumber(a.x) or 0))
        local y = math.max(-1, math.min(1, tonumber(a.y) or 0))
        new[#new + 1] = { math.max(s, now), "stick", "MAIN", { x, y } }
        if e then new[#new + 1] = { e, "stick", "MAIN", { 0, 0 } } end
      end
    end
  end
  -- rule 6: new answer replaces what is waiting; started holds keep their end
  local touched = {}
  for _, e in ipairs(new) do touched[e[3]] = true end
  local kept = {}
  for _, e in ipairs(schedule) do
    if not touched[e[3]] and ((e[2] == "release" and held[e[3]]) or (e[2] == "stick" and e[4][1] == 0 and e[4][2] == 0)) then
      kept[#kept + 1] = e
    end
  end
  for _, e in ipairs(new) do kept[#kept + 1] = e end
  table.sort(kept, function(p, q) return p[1] < q[1] end)
  schedule = kept
  send({ type = "ack", answer_id = answer_id, frame_time_ms = math.floor(now), scheduled = #new, dropped_past = dropped })
end

local function apply_due()
  local now = now_ms()
  while #schedule > 0 and schedule[1][1] <= now do
    local e = table.remove(schedule, 1)
    if e[2] == "press" then if not held[e[3]] then held[e[3]] = now end
    elseif e[2] == "release" then held[e[3]] = nil
    elseif e[2] == "stick" then sticks.MAIN = e[4] end
  end
end

local function pad_state()
  local p = {}
  for _, b in ipairs(BUTTONS) do p["P1 " .. b] = held[b] ~= nil end
  -- the SNES has no stick: MAIN stick becomes the D-pad
  local x, y = sticks.MAIN[1], sticks.MAIN[2]
  if x <= -0.5 then p["P1 Left"] = true end
  if x >= 0.5 then p["P1 Right"] = true end
  if y >= 0.5 then p["P1 Up"] = true end
  if y <= -0.5 then p["P1 Down"] = true end
  return p
end

----------------------------------------------------------------- scoring + human
local function read_counter()
  if not cfg.counter_addr then return end
  local v
  if cfg.counter_size == 3 then v = mainmemory.read_u24_be(cfg.counter_addr)
  elseif (cfg.counter_size or 1) == 2 then v = mainmemory.read_u16_le(cfg.counter_addr)
  else v = mainmemory.read_u8(cfg.counter_addr) end
  if v ~= last_counter then
    last_counter = v
    log("counter " .. v .. " at " .. math.floor(now_ms()) .. " ms")
    send({ type = "counter", value = v, frame_time_ms = math.floor(now_ms()), frame = emu.framecount() })
  end
end

local function record_input()
  local j = joypad.get(1)
  local state, changes, any = {}, {}, false
  for _, b in ipairs(BUTTONS) do state[b] = j[b] == true end
  for _, b in ipairs(BUTTONS) do
    if last_input == nil or last_input[b] ~= state[b] then changes[b] = state[b]; any = true end
  end
  if any then
    last_input = state
    send({ type = "input", changes = changes, frame_time_ms = math.floor(now_ms()), frame = emu.framecount() })
  end
end

----------------------------------------------------------------- messages
local function handle(m)
  local k = m.type
  if k == "config" then
    for key, v in pairs(m) do cfg[key] = v end
    log("config: human=" .. tostring(cfg.human) .. " counter=" .. tostring(cfg.counter_addr))
  elseif k == "want_frame" then want_frame = true
  elseif k == "actions" then accept_actions(m.actions, m.answer_id, m.relative)
  elseif k == "timer" then timer_end_ms = now_ms() + (m.seconds or 0) * 1000
  elseif k == "load_state" or k == "save_state" then
    local ok, err = pcall(function()
      if k == "load_state" then savestate.load(m.path) else savestate.save(m.path) end
    end)
    last_counter = nil
    send({ type = "dev_result", cmd = k, ok = ok, error = ok and nil or tostring(err), result = m.path,
           frame_time_ms = math.floor(now_ms()) })
  elseif k == "read" then
    local out = {}
    for _, r in ipairs(m.reads or {}) do
      local a, t = r[1], r[2]
      out[#out + 1] = (t == "u16") and mainmemory.read_u16_le(a) or mainmemory.read_u8(a)
    end
    send({ type = "dev_result", cmd = "read", ok = true, result = out, frame_time_ms = math.floor(now_ms()) })
  elseif k == "dump" then
    local f = io.open(m.path, "wb")
    local size = mainmemory.getcurrentmemorydomainsize()
    local bytes = mainmemory.read_bytes_as_array(0, size)
    local chunk = {}
    for i = 1, #bytes do chunk[#chunk + 1] = string.char(bytes[i]) end
    f:write(table.concat(chunk)); f:close()
    send({ type = "dev_result", cmd = "dump", ok = true, result = { path = m.path, bytes = size }, frame_time_ms = math.floor(now_ms()) })
  end
end

local function poll()
  for _ = 1, 8 do
    local ok, msg = pcall(comm.socketServerResponse)
    if not ok or msg == nil or msg == "" then return end
    local ok2, m = pcall(json.decode, msg)
    if ok2 and type(m) == "table" then
      local ok3, err = pcall(handle, m)
      if not ok3 then log("handle error: " .. tostring(err)) end
    end
  end
end

----------------------------------------------------------------- main loop
client.SetSoundOn(false)
comm.socketServerSetTimeout(1)
send({ type = "hello", frame_time_ms = math.floor(now_ms()) })
log("bizhawk bridge started")
while true do
  poll()
  if cfg.human then record_input() else
    apply_due()
    joypad.set(pad_state())  -- keys carry "P1 ", so no controller number (that would expect bare names)
  end
  if emu.framecount() % 10 == 0 then read_counter() end
  if want_frame then
    want_frame = false
    local path = cfg.run_dir .. "/_frame.png"
    client.screenshot(path)
    send({ type = "frame", path = path, frame_time_ms = math.floor(now_ms()), frame = emu.framecount(),
           held = cfg.human and {} or held_summary() })
  end
  emu.frameadvance()
end
