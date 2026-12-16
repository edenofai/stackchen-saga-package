-- Only this file sees the Lua standard library. The drawing gets a fresh
-- environment with no host objects, loaders, filesystem, or debug functions.
local source = ...
local commands = {}
local lv = {}

local function number(value, low, high)
    assert(type(value) == "number", "expected a number")
    local n = math.floor(value + 0.5)
    assert(n >= low and n <= high, "expected " .. low .. ".." .. high)
    return n
end

local function emit(kind, color, x, y, ...)
    assert(#commands < 64, "at most 64 drawing commands")
    color = color or "#FFC24A"
    assert(type(color) == "string" and string.match(color, "^#%x%x%x%x%x%x$"), "expected #RRGGBB")
    commands[#commands + 1] = table.concat({
        kind, string.sub(color, 2), number(x, 0, 319), number(y, 0, 239), ...
    }, " ")
end

function lv.rect(x, y, w, h, color)
    emit("rect", color, x, y, number(w, 1, 320), number(h, 1, 240))
end

function lv.circle(x, y, radius, color)
    emit("circle", color, x, y, number(radius, 1, 160))
end

function lv.ring(x, y, radius, color, width)
    emit("ring", color, x, y, number(radius, 1, 160), number(width or 2, 1, 16))
end

function lv.line(x, y, x2, y2, color, width)
    emit("line", color, x, y, number(x2, 0, 319), number(y2, 0, 239), number(width or 2, 1, 16))
end

function lv.label(text, x, y, size, color)
    size = size or 20
    assert(size == 16 or size == 20 or size == 24, "label size must be 16, 20 or 24")
    assert(type(text) == "string" and #text <= 96 and utf8.len(text)
        and string.find(text, "%S") and not string.find(text, "%c"), "expected a short single-line label")
    emit("label", color, x, y, math.tointeger(size), text)
end

-- Copy math so a drawing cannot change the functions used for validation.
local math_copy = {}
for key, value in pairs(math) do math_copy[key] = value end
local env = {lv = lv, math = math_copy, pairs = pairs, ipairs = ipairs, tostring = tostring, tonumber = tonumber}
debug.setmetatable("", nil)  -- also remove implicit string library access via ("..."):method()
local draw = assert(load(source, "drawing", "t", env))
debug.sethook(function() error("drawing instruction limit exceeded") end, "", 200000)
draw()
debug.sethook()
assert(#commands > 0, "empty drawing")
local scene = table.concat(commands, "\n")
assert(#scene <= 4096, "drawing exceeds 4096 bytes")
return scene
