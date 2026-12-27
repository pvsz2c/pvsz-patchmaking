--main.lua  the entance

collectgarbage("setpause", 100)
collectgarbage("setstepmul", 5000)


DEBUG_LUA = false
LUA_DLC = true

if DEBUG_LUA then
	--for debug change to your local install path
	package.path = package.path .. ";/Applications/ZeroBraneStudio.app/Contents/ZeroBraneStudio/lualibs/mobdebug/?.lua;/Applications/ZeroBraneStudio.app/Contents/ZeroBraneStudio/lualibs/?/?.lua;/Applications/ZeroBraneStudio.app/Contents/ZeroBraneStudio/lualibs/?.lua"
	require('mobdebug').start()	--for debug
end


package.path = package.path..";lua/?.lua"
require "functions"

luaApp = require "app"
luaApp:Init()

--[[
--test message router

gLuaMessageRouter:Subscribe(Lua.LMMessageRouter.LuaTestMessage00 ,
	function ()
		print("lua on testMessage00 000000000000")
	end
);

gLuaMessageRouter:Subscribe(Lua.LMMessageRouter.LuaTestMessage31 ,
	function ( v1 ,v2,v3)
		print("lua on testMessage21 v1 = "..v1.." v2 = "..v2.."v3 = "..v3) 
	end
);

--gLuaMessageRouter:PostTestMessage00();
--gLuaMessageRouter:PostTestMessage14(123.4567);
--gLuaEngine.mMessageRouter:Post(LuaTestMessage01);	
]]--

local network = require "network"

--network message process will move to networkProcess.lua later
function OnNetworkMsg( msgID,msgData )
	--do return false end
	return network:OnNetworkMsg(msgID,msgData)
end

--for world map ui message
function OnWorldMapUIMsg( msgID,msgData )
	return false
end

function ReLoadScripts( ... )
	
end

--[[
function DrawUI(graphic)
    luaApp:DrawUI(graphic)
end
]]--



-- pvz2c-ru: "Объявления" (V600) приходят с сервера игры. Перевод - в файле строк, ключи RU_NOTICE_n:
-- исходник|=|перевод, куски JSON, "`" вместо "\". Нет совпадения - текст остаётся китайским.
pcall(function()
	local c = io.open("/proc/self/cmdline", "rb")
	local pkg = string.match(c:read("*a"), "^[%w%._]+")
	c:close()
	local dir = "/sdcard/Android/data/" .. pkg .. "/files/"
	local function translate(s)
		local n = 0
		for _, p in ipairs({ "patches/ru_notice.txt", "No_Backup/pvz2_l.txt" }) do
			local f = io.open(dir .. p, "rb")
			if f then
				local d = f:read("*a")
				f:close()
				local pos = 1
				while true do
					local _, e = string.find(d, "[RU_NOTICE_", pos, true)
					if not e then break end
					pos = e
					local a, b = string.match(d, "^%d+%][\r\n]+([^\r\n]-)|=|([^\r\n]+)", e + 1)
					if a then
						a, b = string.gsub(a, "`", "\\"), string.gsub(b, "`", "\\")
						local i, j = string.find(s, a, 1, true)
						if i then s = string.sub(s, 1, i - 1) .. b .. string.sub(s, j + 1); n = n + 1 end
					end
				end
			end
		end
		return s, n
	end
	local orig = OnNetworkMsg
	OnNetworkMsg = function(id, data)
		if id == "V600" then
			pcall(function()
				local s, n = translate(data.msg)
				if n > 0 then data.msg = s end
				local w = io.open(dir .. "ru_notice.log", "w")
				if w then w:write("replaced ", n, "\n"); w:close() end
			end)
		end
		return orig(id, data)
	end
end)
