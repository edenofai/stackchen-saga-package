-- The drawing gets a fresh environment with selected Lua helpers and no
-- host objects, loaders, filesystem, or debug functions.
local source = ...
local commands = {}
local kinds = {}
local animations = {}
local lv = {}
local screen_width, screen_height = 320, 240
local max_commands, max_animations = 64, 32
local max_radius, max_stroke = 160, 16
local min_anim_ms, max_anim_ms = 50, 30000

-- Raise an error at the given level, like error(), but only blame lines in the drawing.
-- A tail call such as `return lv.circle(...)` removes the drawing's frame, which would
-- otherwise make the position point into this file.
local function fail(message, level)
    local info = debug.getinfo(level + 1, "S")
    if info and info.source == "=drawing" then error(message, level + 1) end
    error("drawing: " .. message, 0)
end

local function number(kind, argument, value, low, high, level)
    if type(value) ~= "number" then
        fail(string.format("lv.%s %s: expected a number, got %s", kind, argument, type(value)), level or 3)
    end
    local n = math.floor(value + 0.5)
    if not (n >= low and n <= high) then
        fail(string.format("lv.%s %s: expected %d..%d, got %s", kind, argument, low, high, value), level or 3)
    end
    return n
end

-- Format each command directly, without a temporary table of fields.
local formats = {
    rect = "rect %s %d %d %d %d",
    circle = "circle %s %d %d %d",
    ring = "ring %s %d %d %d %d",
    line = "line %s %d %d %d %d %d",
    label = "label %s %d %d %d %s",
}

local function emit(kind, color, x, y, ...)
    if #commands >= max_commands then
        fail("lv." .. kind .. ": at most " .. max_commands .. " drawing commands", 3)
    end
    local rgb = "FFC24A"
    if color then
        rgb = type(color) == "string" and string.match(color, "^#(%x%x%x%x%x%x)$")
        if not rgb then fail("lv." .. kind .. " color: expected #RRGGBB", 3) end
    end
    -- Coordinate validation goes through emit, one more frame than the shape-specific arguments.
    local id = #commands + 1
    commands[id] = string.format(formats[kind], rgb,
        number(kind, "x", x, -screen_width, 2 * screen_width - 1, 4),
        number(kind, "y", y, -screen_height, 2 * screen_height - 1, 4), ...)
    kinds[id] = kind
    return id
end

-- Keep each shape wrapper on the stack so emit can report the drawing's call site.
function lv.rect(x, y, w, h, color)
    local id = emit("rect", color, x, y, number("rect", "w", w, 1, screen_width), number("rect", "h", h, 1, screen_height))
    return id
end

function lv.circle(x, y, radius, color)
    local id = emit("circle", color, x, y, number("circle", "radius", radius, 1, max_radius))
    return id
end

function lv.ring(x, y, radius, color, width)
    local id = emit("ring", color, x, y,
        number("ring", "radius", radius, 1, max_radius), number("ring", "width", width or 2, 1, max_stroke))
    return id
end

function lv.line(x, y, x2, y2, color, width)
    local id = emit("line", color, x, y,
        number("line", "x2", x2, -screen_width, 2 * screen_width - 1),
        number("line", "y2", y2, -screen_height, 2 * screen_height - 1),
        number("line", "width", width or 2, 1, max_stroke))
    return id
end

function lv.label(text, x, y, size, color)
    size = size or 20
    if size ~= 16 and size ~= 20 and size ~= 24 then
        fail("lv.label size: expected 16, 20 or 24", 2)
    end
    if type(text) ~= "string" or #text > 96 or not utf8.len(text) or not string.find(text, "%S") then
        fail("lv.label text: expected a nonblank single-line label of at most 96 UTF-8 bytes", 2)
    end
    -- Keep this in sync with the firmware scene parser and the Montserrat text glyphs.
    for _, codepoint in utf8.codes(text) do
        if (codepoint < 32 or codepoint > 126) and codepoint ~= 0x00B0 and codepoint ~= 0x2022 then
            fail(string.format(
                "lv.label text: unsupported character U+%04X (use printable ASCII, degree sign or bullet)", codepoint), 2)
        end
    end
    local id = emit("label", color, x, y, math.tointeger(size), text)
    return id
end

local anim_props = {
    x = {low = -screen_width, high = 2 * screen_width - 1},
    y = {low = -screen_height, high = 2 * screen_height - 1},
    w = {low = 1, high = screen_width, kinds = {rect = true}},
    h = {low = 1, high = screen_height, kinds = {rect = true}},
    radius = {low = 1, high = max_radius, kinds = {circle = true, ring = true}},
    width = {low = 1, high = max_stroke, kinds = {ring = true, line = true}},
    x2 = {low = -screen_width, high = 2 * screen_width - 1, kinds = {line = true}},
    y2 = {low = -screen_height, high = 2 * screen_height - 1, kinds = {line = true}},
}
local eases = {linear = true, ease_in = true, ease_out = true, ease_in_out = true, overshoot = true, bounce = true}
local modes = {once = true, loop = true, pingpong = true}

local function check_shape(fn, shape)
    if math.type(shape) ~= "integer" or shape < 1 or shape > #commands then
        fail(string.format("lv.%s shape: expected a shape returned by lv.*", fn), 3)
    end
end

local function anim_timing(fn, ms, ease, mode, delay)
    if #animations >= max_animations then
        fail("lv." .. fn .. ": at most " .. max_animations .. " animations", 3)
    end
    if ease == nil then ease = fn == "orbit" and "linear" or "ease_in_out" end
    if mode == nil then mode = fn == "orbit" and "loop" or "once" end
    if delay == nil then delay = 0 end
    if type(ease) ~= "string" or not eases[ease] then
        fail("lv." .. fn .. " ease: expected linear, ease_in, ease_out, ease_in_out, overshoot or bounce", 3)
    end
    if type(mode) ~= "string" or not modes[mode] then
        fail("lv." .. fn .. " mode: expected once, loop or pingpong", 3)
    end
    return number(fn, "ms", ms, min_anim_ms, max_anim_ms, 4), ease, mode, number(fn, "delay", delay, 0, max_anim_ms, 4)
end

function lv.anim(shape, prop, from, to, ms, ease, mode, delay)
    check_shape("anim", shape)
    local kind = kinds[shape]
    local spec = type(prop) == "string" and anim_props[prop] or nil
    if not spec then
        fail("lv.anim prop: expected x, y, w, h, radius, width, x2 or y2", 2)
    end
    if spec.kinds and not spec.kinds[kind] then
        fail(string.format("lv.anim prop: %s is not valid for %s", prop, kind), 2)
    end
    local from_n = number("anim", "from", from, spec.low, spec.high)
    local to_n = number("anim", "to", to, spec.low, spec.high)
    local dur, ease_s, mode_s, delay_n = anim_timing("anim", ms, ease, mode, delay)
    animations[#animations + 1] = string.format("anim %d %s %d %d %d %s %s %d",
        shape - 1, prop, from_n, to_n, dur, ease_s, mode_s, delay_n)
end

function lv.orbit(shape, cx, cy, radius, from_deg, to_deg, ms, ease, mode, delay)
    check_shape("orbit", shape)
    local cx_n = number("orbit", "cx", cx, -screen_width, 2 * screen_width - 1)
    local cy_n = number("orbit", "cy", cy, -screen_height, 2 * screen_height - 1)
    local r_n = number("orbit", "radius", radius, 1, screen_width)
    local from_n = number("orbit", "from_deg", from_deg, -3600, 3600)
    local to_n = number("orbit", "to_deg", to_deg, -3600, 3600)
    local dur, ease_s, mode_s, delay_n = anim_timing("orbit", ms, ease, mode, delay)
    animations[#animations + 1] = string.format("orbit %d %d %d %d %d %d %d %s %s %d",
        shape - 1, cx_n, cy_n, r_n, from_n, to_n, dur, ease_s, mode_s, delay_n)
end

-- Give the drawing its own library tables so it cannot change validation.
local math_copy = {}
for key, value in pairs(math) do math_copy[key] = value end
local env = {
    lv = lv, math = math_copy, pairs = pairs, ipairs = ipairs, tostring = tostring, tonumber = tonumber,
    type = type, select = select,
    string = {format = string.format, sub = string.sub, upper = string.upper, lower = string.lower, len = string.len},
    table = {insert = table.insert, concat = table.concat, unpack = table.unpack},
    print = function() end,  -- stdout is reserved for compiled drawing commands
}
debug.setmetatable("", nil)  -- also remove implicit string library access via ("..."):method()
local draw, syntax_error = load(source, "=drawing", "t", env)
if not draw then error(syntax_error, 0) end
debug.sethook(function() error("drawing instruction limit exceeded", 0) end, "", 200000)
draw()
debug.sethook()
if #commands == 0 then error("empty drawing", 0) end
local scene = table.concat(commands, "\n")
if #animations > 0 then
    scene = scene .. "\n" .. table.concat(animations, "\n")
end
if #scene > 4096 then error("drawing exceeds 4096 bytes", 0) end
return scene
