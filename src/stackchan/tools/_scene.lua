-- The drawing gets a fresh environment with selected Lua helpers and no
-- host objects, loaders, filesystem, or debug functions.
local source = ...
local commands = {}
local lv = {}
local screen_width, screen_height = 320, 240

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

local function emit(kind, color, x, y, ...)
    if #commands >= 64 then
        fail("lv." .. kind .. ": at most 64 drawing commands", 3)
    end
    color = color or "#FFC24A"
    if type(color) ~= "string" or not string.match(color, "^#%x%x%x%x%x%x$") then
        fail("lv." .. kind .. " color: expected #RRGGBB", 3)
    end
    -- Coordinate validation goes through emit, one more frame than the shape-specific arguments.
    commands[#commands + 1] = table.concat({
        kind, string.sub(color, 2),
        number(kind, "x", x, -screen_width, 2 * screen_width - 1, 4),
        number(kind, "y", y, -screen_height, 2 * screen_height - 1, 4), ...
    }, " ")
end

function lv.rect(x, y, w, h, color)
    emit("rect", color, x, y, number("rect", "w", w, 1, screen_width), number("rect", "h", h, 1, screen_height))
end

function lv.circle(x, y, radius, color)
    emit("circle", color, x, y, number("circle", "radius", radius, 1, 160))
end

function lv.ring(x, y, radius, color, width)
    emit("ring", color, x, y, number("ring", "radius", radius, 1, 160), number("ring", "width", width or 2, 1, 16))
end

function lv.line(x, y, x2, y2, color, width)
    emit("line", color, x, y,
        number("line", "x2", x2, -screen_width, 2 * screen_width - 1),
        number("line", "y2", y2, -screen_height, 2 * screen_height - 1),
        number("line", "width", width or 2, 1, 16))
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
    emit("label", color, x, y, math.tointeger(size), text)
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
if #scene > 4096 then error("drawing exceeds 4096 bytes", 0) end
return scene
