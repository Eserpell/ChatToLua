-- ChatToLua script: test
-- Defined: 2026-03-17T22:00:10
-- Parameters: dx (default: 0.1), d_pitch (default: 0.785398)

function test(params)
    params = params or {}
    local dx = params.dx or 0.1
    local d_pitch = params.d_pitch or 0.785398

    robot.move_incrementally(dx, 0.0, 0.0, 0.0, 0.0, 0.0)
    if robot.get_state("position_reached") == 1.0 then
        robot.move_incrementally(0.0, 0.0, 0.0, 0.0, d_pitch, 0.0)
    end
end
