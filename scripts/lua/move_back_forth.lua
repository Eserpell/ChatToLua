-- ChatToLua script: move_back_forth
-- Defined: 2026-03-20T12:23:58
-- Parameters: iterations (default: 5.0), x (default: 0.5)

function move_back_forth(params)
    params = params or {}
    local iterations = params.iterations or 5.0
    local x = params.x or 0.5

    for i = 1, 5 do
        robot.move_to_pose(table.unpack(home))
        repeat
            robot.end_step()
        until robot.get_state("target_position_reached") == 1.0
        robot.standby()
        robot.move_to_pose(table.unpack(ready_position))
        repeat
            robot.end_step()
        until robot.get_state("target_position_reached") == 1.0
        robot.standby()
    end
end
